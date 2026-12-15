#include "video_overlay.h"

#include <mfapi.h>
#include <mfplay.h>

namespace {

constexpr wchar_t kOverlayClass[] = L"MixcutVideoOverlay";
bool g_media_foundation_started = false;

}  // namespace

VideoOverlay& VideoOverlay::Get() {
  static VideoOverlay instance;
  return instance;
}

void VideoOverlay::Attach(HWND top_level) { parent_ = top_level; }

bool VideoOverlay::EnsureWindow() {
  if (window_) {
    return true;
  }
  if (!parent_) {
    return false;
  }
  HINSTANCE instance = GetModuleHandle(nullptr);
  WNDCLASS wc = {};
  wc.lpfnWndProc = DefWindowProc;
  wc.hInstance = instance;
  wc.lpszClassName = kOverlayClass;
  wc.hbrBackground = static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH));
  wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
  RegisterClass(&wc);

  // 和 Flutter 视图同级挂在顶层窗口下：后创建的兄弟窗口天然盖在 Flutter 内容之上。
  window_ = CreateWindowEx(0, kOverlayClass, L"", WS_CHILD | WS_CLIPSIBLINGS, 0, 0,
                           16, 9, parent_, nullptr, instance, nullptr);
  return window_ != nullptr;
}

bool VideoOverlay::Open(const std::wstring& path, const RECT& bounds) {
  if (!EnsureWindow()) {
    return false;
  }
  ReleasePlayer();
  SetBounds(bounds);

  if (!g_media_foundation_started) {
    if (FAILED(MFStartup(MF_VERSION, MFSTARTUP_LITE))) {
      return false;
    }
    g_media_foundation_started = true;
  }

  // fStartPlayback = FALSE：先建好播放器，等调用方把窗口位置摆正再开播。
  HRESULT hr = MFPCreateMediaPlayer(path.c_str(), FALSE, MFP_OPTION_NONE, nullptr,
                                    window_, &player_);
  if (FAILED(hr) || player_ == nullptr) {
    player_ = nullptr;
    return false;
  }
  ShowWindow(window_, SW_SHOW);
  UpdateWindow(window_);
  player_->Play();
  return true;
}

void VideoOverlay::SetBounds(const RECT& bounds) {
  if (!window_) {
    return;
  }
  SetWindowPos(window_, HWND_TOP, bounds.left, bounds.top,
               bounds.right - bounds.left, bounds.bottom - bounds.top,
               SWP_NOACTIVATE | SWP_SHOWWINDOW);
}

bool VideoOverlay::Play() {
  return player_ != nullptr && SUCCEEDED(player_->Play());
}

bool VideoOverlay::Pause() {
  return player_ != nullptr && SUCCEEDED(player_->Pause());
}

bool VideoOverlay::Seek(double seconds) {
  if (!player_) {
    return false;
  }
  PROPVARIANT position;
  PropVariantInit(&position);
  position.vt = VT_I8;
  position.hVal.QuadPart = static_cast<LONGLONG>(seconds * 10000000.0);
  HRESULT hr = player_->SetPosition(MFP_POSITIONTYPE_100NS, &position);
  PropVariantClear(&position);
  return SUCCEEDED(hr);
}

double VideoOverlay::Duration() {
  if (!player_) {
    return 0.0;
  }
  PROPVARIANT value;
  PropVariantInit(&value);
  double seconds = 0.0;
  if (SUCCEEDED(player_->GetDuration(MFP_POSITIONTYPE_100NS, &value)) &&
      value.vt == VT_I8) {
    seconds = static_cast<double>(value.hVal.QuadPart) / 10000000.0;
  }
  PropVariantClear(&value);
  return seconds;
}

double VideoOverlay::Position() {
  if (!player_) {
    return 0.0;
  }
  PROPVARIANT value;
  PropVariantInit(&value);
  double seconds = 0.0;
  if (SUCCEEDED(player_->GetPosition(MFP_POSITIONTYPE_100NS, &value)) &&
      value.vt == VT_I8) {
    seconds = static_cast<double>(value.hVal.QuadPart) / 10000000.0;
  }
  PropVariantClear(&value);
  return seconds;
}

bool VideoOverlay::IsPlaying() {
  if (!player_) {
    return false;
  }
  MFP_MEDIAPLAYER_STATE state = MFP_MEDIAPLAYER_STATE_EMPTY;
  if (FAILED(player_->GetState(&state))) {
    return false;
  }
  return state == MFP_MEDIAPLAYER_STATE_PLAYING;
}

void VideoOverlay::Close() {
  ReleasePlayer();
  if (window_) {
    ShowWindow(window_, SW_HIDE);
  }
}

void VideoOverlay::ReleasePlayer() {
  if (player_) {
    player_->Shutdown();
    player_->Release();
    player_ = nullptr;
  }
}
