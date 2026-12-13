"""本地大模型客户端：Ollama /api/chat，JSON 模式 + 重试 + 全量延时埋点。"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Iterable

import httpx

from .config import LLMConfig
from .tracing import Tracer


class LLMUnavailable(RuntimeError):
    pass


class LLMClient:
    def __init__(self, cfg: LLMConfig, tracer: Tracer) -> None:
        self.cfg = cfg
        self.tracer = tracer
        self._client = httpx.Client(
            trust_env=cfg.trust_env_proxy,
            timeout=httpx.Timeout(cfg.timeout_s, connect=10.0),
        )
        self._available: bool | None = None
        self._warmed: set[str] = set()
        self._models: set[str] = set()

    # ---------- 健康检查 ----------
    def available(self) -> bool:
        if self._available is not None:
            return self._available
        if not self.cfg.enabled:
            self._available = False
            return False
        try:
            with self.tracer.span("llm_probe", "health", budget_s=10) as sp:
                resp = self._client.get(f"{self.cfg.host}/api/tags")
                resp.raise_for_status()
                names = [m.get("name", "") for m in resp.json().get("models", [])]
                self._models = set(names)
                hit = any(n == self.cfg.model or n.startswith(self.cfg.model) for n in names)
                sp.attrs["models"] = names
                sp.attrs["model_found"] = hit
            if not hit:
                self.tracer.degrade("llm", f"本地未找到模型 {self.cfg.model}，将走规则兜底")
            self._available = hit
        except Exception as exc:  # noqa: BLE001
            self.tracer.degrade("llm", f"大模型服务不可达：{type(exc).__name__} {exc}")
            self._available = False
        return self._available

    def warmup(self, model: str | None = None) -> None:
        """预热模型，避免首次推理把加载时间算进业务环节。"""
        name = model or self.cfg.model
        if name in self._warmed or not self.available():
            return
        try:
            self._post(
                [{"role": "user", "content": "回复 ok"}],
                json_mode=False,
                stage="llm_warmup",
                name="warmup",
                num_predict=8,
                temperature=0.0,
                model=name,
            )
            self._warmed.add(name)
        except Exception as exc:  # noqa: BLE001
            self.tracer.degrade("llm_warmup", f"预热失败：{exc}")

    def has_model(self, model: str) -> bool:
        """本地是否真的存在该模型；不做跨模型回落，避免把图像交给文本模型。"""
        if not model or not self.available():
            return False
        return any(n == model or n.startswith(model) for n in self._models)

    def release(self, model: str) -> None:
        """释放指定模型的显存；用于切换 3b/7b 前避免两者同时驻留导致层被挤到 CPU。"""
        if not self.cfg.enabled or not model:
            return
        try:
            self._client.post(
                f"{self.cfg.host}/api/generate",
                json={"model": model, "keep_alive": 0},
                timeout=15.0,
            )
        except Exception:  # noqa: BLE001 - 释放失败不影响主流程
            pass

    def unload(self, extra: Iterable[str] | None = None) -> None:
        """让本地服务立即释放权重显存（keep_alive=0），保证 ASR 能独占显卡。

        除了描述/主线两个文本模型，还要带上视觉模型：上次任务若是视觉分支，
        残留的 qwen2.5vl 会一直占着 2.8GB，和 ASR 抢卡。
        """
        if not self.cfg.enabled:
            return
        models = {self.cfg.model, self.cfg.model_outline, *(extra or ())}
        for model in models:
            if not model:
                continue
            try:
                self._client.post(
                    f"{self.cfg.host}/api/generate",
                    json={"model": model, "keep_alive": 0},
                    timeout=30.0,
                )
            except Exception:  # noqa: BLE001 - 释放失败不影响主流程
                pass

    def resolve_model(self, preferred: str | None) -> str:
        """首选模型不存在时回落到默认模型，避免因模型缺失整条链路失败。"""
        if not preferred or preferred == self.cfg.model:
            return self.cfg.model
        if preferred in self._models:
            return preferred
        base, _, tag = preferred.partition(":")
        for name in self._models:
            name_base, _, name_tag = name.partition(":")
            # 只接受同族且参数一致的量化标签差异，避免把 14b 的需求错配到 7b
            if name_base == base and (name_tag.startswith(tag) or (name_tag and tag.startswith(name_tag))):
                return name
        return self.cfg.model

    # ---------- 核心调用 ----------
    def chat_json(
        self,
        system: str,
        user: str,
        stage: str,
        name: str = "chat_json",
        temperature: float | None = None,
        num_predict: int | None = None,
        attempts: int = 2,
        model: str | None = None,
        schema: dict[str, Any] | None = None,
        images: list[str] | None = None,
        repeat_penalty: float | None = None,
    ) -> dict[str, Any]:
        if not self.available():
            raise LLMUnavailable("本地大模型不可用")
        resolved = self.resolve_model(model)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        # Ollama 多模态：images 挂在 user 消息上，值为 base64（不带 data URL 前缀）
        if images:
            messages[1]["images"] = list(images)
        last_err: Exception | None = None
        for i in range(attempts):
            try:
                text, meta = self._post(
                    messages,
                    json_mode=True,
                    stage=stage,
                    name=name,
                    temperature=temperature,
                    num_predict=num_predict,
                    attempt=i + 1,
                    model=resolved,
                    schema=schema,
                    repeat_penalty=repeat_penalty,
                )
                data = _parse_json(text)
                if data is not None:
                    return data
                last_err = ValueError("返回内容不是合法 JSON")
                messages = messages + [
                    {"role": "assistant", "content": text[:2000]},
                    {"role": "user", "content": "上面内容不是合法 JSON。只输出一个 JSON 对象，不要任何解释或代码块。"},
                ]
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                time.sleep(0.5 * (i + 1))
        raise LLMUnavailable(f"大模型调用失败：{last_err}")

    def _post(
        self,
        messages: list[dict[str, Any]],
        json_mode: bool,
        stage: str,
        name: str,
        temperature: float | None = None,
        num_predict: int | None = None,
        attempt: int = 1,
        model: str | None = None,
        schema: dict[str, Any] | None = None,
        repeat_penalty: float | None = None,
    ) -> tuple[str, dict[str, Any]]:
        model_name = model or self.cfg.model
        options: dict[str, Any] = {
            "temperature": self.cfg.temperature if temperature is None else temperature,
            "num_ctx": self.cfg.num_ctx,
            "num_predict": num_predict or self.cfg.num_predict,
        }
        # 3B 级视觉模型在结构化输出下容易进重复循环，必须显式加惩罚
        if repeat_penalty and repeat_penalty > 0:
            options["repeat_penalty"] = repeat_penalty
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "stream": False,
            "keep_alive": self.cfg.keep_alive,
            "options": options,
        }
        if json_mode:
            # 传 schema 时由 Ollama 的语法约束保证输出结构；否则退回普通 JSON 模式
            payload["format"] = schema or "json"

        with self.tracer.span(
            stage,
            name,
            model=model_name,
            attempt=attempt,
            json_mode=json_mode,
            structured=bool(schema),
            prompt_chars=sum(len(m.get("content", "")) for m in messages),
            budget_s=self.cfg.timeout_s,
        ) as sp:
            started = time.perf_counter()
            resp = self._client.post(f"{self.cfg.host}/api/chat", json=payload)
            # 旧版 Ollama 不支持 JSON Schema 时退回普通 JSON 模式，避免整条链路失败
            if resp.status_code == 400 and schema:
                self.tracer.log("结构化输出不受支持，回退 JSON 模式", status=resp.status_code)
                payload["format"] = "json"
                resp = self._client.post(f"{self.cfg.host}/api/chat", json=payload)
            resp.raise_for_status()
            body = resp.json()
            elapsed_ms = (time.perf_counter() - started) * 1000
            content = (body.get("message") or {}).get("content", "")
            eval_count = int(body.get("eval_count") or 0)
            eval_duration_ns = int(body.get("eval_duration") or 0)
            tok_per_s = (
                round(eval_count / (eval_duration_ns / 1e9), 2) if eval_duration_ns > 0 else None
            )
            sp.attrs.update(
                {
                    "prompt_tokens": int(body.get("prompt_eval_count") or 0),
                    "eval_tokens": eval_count,
                    "output_chars": len(content),
                    "tokens_per_s": tok_per_s,
                    "load_ms": round(int(body.get("load_duration") or 0) / 1e6, 1),
                    "wall_ms": round(elapsed_ms, 1),
                }
            )
            return content, sp.attrs

    def close(self) -> None:
        self._client.close()


def _parse_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    if not text:
        return None
    # 去掉 ```json 围栏
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    # 截取最外层大括号
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
    return None
