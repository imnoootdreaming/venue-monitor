using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;
using System.Drawing;

internal static class VenueLauncher
{
    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, @".venv\Scripts\pythonw.exe");
        string packages = Path.Combine(root, @".venv\Lib\site-packages");
        using (Mutex mutex = new Mutex(false, @"Local\XmuSportsDesktop-" + root.ToUpperInvariant().GetHashCode()))
        {
            if (!mutex.WaitOne(0)) {
                MessageBox.Show("场馆提醒已经打开，请切换到已有窗口。", "场馆提醒");
                return 0;
            }
            try {
                if (!File.Exists(Path.Combine(root, "desktop.pyw")))
                    throw new IOException("请把场馆提醒.exe 放在项目目录，与 desktop.pyw 放在一起。");
                if (!File.Exists(python) || !Directory.Exists(Path.Combine(packages, "dotenv"))
                    || !Directory.Exists(Path.Combine(packages, "pywinauto"))
                    || !Directory.Exists(Path.Combine(packages, "PIL"))) {
                    string localUv = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), @".local\bin\uv.exe");
                    var setup = StartInfo(File.Exists(localUv) ? localUv : "uv.exe", "sync --locked --group binding", root);
                    using (Form progress = new Form()) {
                        progress.Text = "场馆提醒";
                        progress.StartPosition = FormStartPosition.CenterScreen;
                        progress.ClientSize = new Size(340, 82);
                        progress.ControlBox = false;
                        progress.Controls.Add(new Label {Text = "正在准备运行环境，首次启动需要联网…", AutoSize = true, Left = 20, Top = 28});
                        progress.Show();
                        using (Process p = Process.Start(setup)) {
                            while (!p.WaitForExit(100)) Application.DoEvents();
                            if (p.ExitCode != 0) throw new IOException("准备运行环境失败。请确认网络可用，并保留项目的 uv.lock 文件，再重新打开。");
                        }
                    }
                }
                string options = args.Length == 1 && args[0] == "--check-ui" ? " --check-ui" : "";
                using (Process ui = Process.Start(StartInfo(python, "desktop.pyw" + options, root))) {
                    ui.WaitForExit();
                    return ui.ExitCode;
                }
            } catch (System.ComponentModel.Win32Exception e) {
                MessageBox.Show("无法启动运行环境。请检查 uv 是否已经安装。\n" + e.Message, "场馆提醒");
            } catch (Exception e) {
                MessageBox.Show(e.Message, "场馆提醒");
            } finally {
                mutex.ReleaseMutex();
            }
            return 1;
        }
    }

    private static ProcessStartInfo StartInfo(string file, string arguments, string root) {
        return new ProcessStartInfo(file, arguments) {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true
        };
    }
}
