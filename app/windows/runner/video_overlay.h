#ifndef RUNNER_VIDEO_OVERLAY_H_
#define RUNNER_VIDEO_OVERLAY_H_

#include <windows.h>

#include <mfplay.h>

#include <string>

// 用 Media Foundation 的 MFPlay 在应用窗口里内嵌一块视频画面，
// 预览不再依赖系统外部播放器（那边经常因为没有文件关联而打不开）。
class VideoOverlay {
 public:
  static VideoOverlay& Get();

  // 记录宿主窗口（Flutter 顶层窗口），画面作为它的子窗口覆盖在 Flutter 内容之上。
  void Attach(HWND top_level);

  bool Open(const std::wstring& path, const RECT& bounds);
  void SetBounds(const RECT& bounds);
  bool Play();
  bool Pause();
  bool Seek(double seconds);
  double Duration();
  double Position();
  bool IsPlaying();
  void Close();

 private:
  VideoOverlay() = default;

  bool EnsureWindow();
  void ReleasePlayer();

  HWND parent_ = nullptr;
  HWND window_ = nullptr;
  IMFPMediaPlayer* player_ = nullptr;
};

#endif  // RUNNER_VIDEO_OVERLAY_H_
