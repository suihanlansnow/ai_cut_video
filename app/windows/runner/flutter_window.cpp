#include "flutter_window.h"

#include <optional>

#include "flutter/generated_plugin_registrant.h"
#include "video_overlay.h"

namespace {

// Flutter 传过来的是 UTF-8 字符串，Media Foundation 要宽字符。
std::wstring Utf8ToWide(const std::string& text) {
  if (text.empty()) {
    return std::wstring();
  }
  int length = MultiByteToWideChar(CP_UTF8, 0, text.c_str(),
                                   static_cast<int>(text.size()), nullptr, 0);
  if (length <= 0) {
    return std::wstring();
  }
  std::wstring wide(static_cast<size_t>(length), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, text.c_str(), static_cast<int>(text.size()),
                      wide.data(), length);
  return wide;
}

int ArgInt(const flutter::EncodableMap* args, const char* key, int fallback) {
  if (args == nullptr) {
    return fallback;
  }
  auto it = args->find(flutter::EncodableValue(key));
  if (it == args->end()) {
    return fallback;
  }
  if (const int32_t* value = std::get_if<int32_t>(&it->second)) {
    return *value;
  }
  if (const int64_t* value = std::get_if<int64_t>(&it->second)) {
    return static_cast<int>(*value);
  }
  if (const double* value = std::get_if<double>(&it->second)) {
    return static_cast<int>(*value);
  }
  return fallback;
}

std::string ArgString(const flutter::EncodableMap* args, const char* key) {
  if (args == nullptr) {
    return std::string();
  }
  auto it = args->find(flutter::EncodableValue(key));
  if (it == args->end()) {
    return std::string();
  }
  if (const std::string* value = std::get_if<std::string>(&it->second)) {
    return *value;
  }
  return std::string();
}

double ArgDouble(const flutter::EncodableMap* args, const char* key,
                 double fallback) {
  if (args == nullptr) {
    return fallback;
  }
  auto it = args->find(flutter::EncodableValue(key));
  if (it == args->end()) {
    return fallback;
  }
  if (const double* value = std::get_if<double>(&it->second)) {
    return *value;
  }
  if (const int32_t* value = std::get_if<int32_t>(&it->second)) {
    return static_cast<double>(*value);
  }
  if (const int64_t* value = std::get_if<int64_t>(&it->second)) {
    return static_cast<double>(*value);
  }
  return fallback;
}

RECT ArgRect(const flutter::EncodableMap* args) {
  const int x = ArgInt(args, "x", 0);
  const int y = ArgInt(args, "y", 0);
  const int w = ArgInt(args, "w", 0);
  const int h = ArgInt(args, "h", 0);
  RECT rect;
  rect.left = x;
  rect.top = y;
  rect.right = x + (w > 0 ? w : 0);
  rect.bottom = y + (h > 0 ? h : 0);
  return rect;
}

flutter::EncodableMap StatusOf(VideoOverlay& overlay) {
  flutter::EncodableMap status;
  status[flutter::EncodableValue("pos")] = flutter::EncodableValue(overlay.Position());
  status[flutter::EncodableValue("dur")] = flutter::EncodableValue(overlay.Duration());
  status[flutter::EncodableValue("playing")] = flutter::EncodableValue(overlay.IsPlaying());
  return status;
}

}  // namespace

FlutterWindow::FlutterWindow(const flutter::DartProject& project)
    : project_(project) {}

FlutterWindow::~FlutterWindow() {}

bool FlutterWindow::OnCreate() {
  if (!Win32Window::OnCreate()) {
    return false;
  }

  RECT frame = GetClientArea();

  // The size here must match the window dimensions to avoid unnecessary surface
  // creation / destruction in the startup path.
  flutter_controller_ = std::make_unique<flutter::FlutterViewController>(
      frame.right - frame.left, frame.bottom - frame.top, project_);
  // Ensure that basic setup of the controller was successful.
  if (!flutter_controller_->engine() || !flutter_controller_->view()) {
    return false;
  }
  RegisterPlugins(flutter_controller_->engine());
  SetChildContent(flutter_controller_->view()->GetNativeWindow());

  RegisterPlayerChannel();

  flutter_controller_->engine()->SetNextFrameCallback([&]() {
    this->Show();
  });

  // Flutter can complete the first frame before the "show window" callback is
  // registered. The following call ensures a frame is pending to ensure the
  // window is shown. It is a no-op if the first frame hasn't completed yet.
  flutter_controller_->ForceRedraw();

  return true;
}

void FlutterWindow::OnDestroy() {
  VideoOverlay::Get().Close();
  player_channel_.reset();
  if (flutter_controller_) {
    flutter_controller_ = nullptr;
  }

  Win32Window::OnDestroy();
}

void FlutterWindow::RegisterPlayerChannel() {
  VideoOverlay::Get().Attach(GetHandle());
  player_channel_ = std::make_unique<PlayerChannel>(
      flutter_controller_->engine()->messenger(), "mixcut/player",
      &flutter::StandardMethodCodec::GetInstance());
  player_channel_->SetMethodCallHandler(
      [this](const flutter::MethodCall<flutter::EncodableValue>& call,
             std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>>
                 result) { HandlePlayerCall(call, std::move(result)); });
}

void FlutterWindow::HandlePlayerCall(
    const flutter::MethodCall<flutter::EncodableValue>& call,
    std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>> result) {
  VideoOverlay& overlay = VideoOverlay::Get();
  const auto* args = std::get_if<flutter::EncodableMap>(call.arguments());
  const std::string& method = call.method_name();

  if (method == "open") {
    const std::string path = ArgString(args, "path");
    if (path.empty()) {
      result->Error("bad_args", "path is empty");
      return;
    }
    const RECT bounds = ArgRect(args);
    if (!overlay.Open(Utf8ToWide(path), bounds)) {
      result->Error("open_failed", "无法解码该文件（编码不受系统支持）");
      return;
    }
    flutter::EncodableMap payload = StatusOf(overlay);
    payload[flutter::EncodableValue("ok")] = flutter::EncodableValue(true);
    result->Success(flutter::EncodableValue(payload));
    return;
  }

  if (method == "bounds") {
    overlay.SetBounds(ArgRect(args));
    result->Success();
    return;
  }

  if (method == "play") {
    result->Success(flutter::EncodableValue(overlay.Play()));
    return;
  }

  if (method == "pause") {
    result->Success(flutter::EncodableValue(overlay.Pause()));
    return;
  }

  if (method == "seek") {
    overlay.Seek(ArgDouble(args, "pos", 0.0));
    result->Success();
    return;
  }

  if (method == "status") {
    result->Success(flutter::EncodableValue(StatusOf(overlay)));
    return;
  }

  if (method == "close") {
    overlay.Close();
    result->Success();
    return;
  }

  result->NotImplemented();
}

LRESULT
FlutterWindow::MessageHandler(HWND hwnd, UINT const message,
                              WPARAM const wparam,
                              LPARAM const lparam) noexcept {
  // Give Flutter, including plugins, an opportunity to handle window messages.
  if (flutter_controller_) {
    std::optional<LRESULT> result =
        flutter_controller_->HandleTopLevelWindowProc(hwnd, message, wparam,
                                                      lparam);
    if (result) {
      return *result;
    }
  }

  switch (message) {
    case WM_FONTCHANGE:
      flutter_controller_->engine()->ReloadSystemFonts();
      break;
  }

  return Win32Window::MessageHandler(hwnd, message, wparam, lparam);
}
