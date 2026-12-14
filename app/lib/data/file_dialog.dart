import 'dart:io';

/// 调用系统自带的文件选择框，返回用户选中的视频路径；取消或平台不支持时返回 null。
///
/// 桌面端没有内置的文件选择器封装，这里直接借 Windows 的 OpenFileDialog，
/// 避免为一个对话框引入额外的原生插件依赖。
Future<String?> pickVideoFile() async {
  if (!Platform.isWindows) return null;
  const script = r'''
Add-Type -AssemblyName System.Windows.Forms
$d = New-Object System.Windows.Forms.OpenFileDialog
$d.Title = '选择视频文件'
$d.Filter = '视频文件|*.mp4;*.mov;*.mkv;*.avi;*.webm;*.ts;*.m2ts;*.mpg;*.mpeg;*.vob|所有文件|*.*'
$d.CheckFileExists = $true
$d.Multiselect = $false
if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.WriteLine($d.FileName) }
''';
  try {
    final r = await Process.run(
      'powershell',
      ['-NoProfile', '-STA', '-Command', script],
    );
    final picked = (r.stdout as String).trim();
    if (r.exitCode != 0 || picked.isEmpty) return null;
    return picked;
  } catch (_) {
    return null;
  }
}
