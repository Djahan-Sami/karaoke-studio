using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Threading;
using System.Windows.Forms;

namespace KaraokeStudioLauncher
{
    internal static class Program
    {
        [STAThread]
        private static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new KaraokeStudioContext());
        }
    }

    internal sealed class KaraokeStudioContext : ApplicationContext
    {
        private const string AppUrl = "http://127.0.0.1:8000/";
        private readonly NotifyIcon trayIcon;
        private readonly Control dispatcher;
        private Process serverProcess;

        public KaraokeStudioContext()
        {
            dispatcher = new Control();
            dispatcher.CreateControl();

            var menu = new ContextMenuStrip();
            menu.Items.Add("Ouvrir Karaoke Studio", null, delegate { OpenBrowser(); });
            menu.Items.Add("Arrêter", null, delegate { ExitThread(); });
            trayIcon = new NotifyIcon
            {
                Icon = SystemIcons.Information,
                Text = "Karaoke Studio",
                ContextMenuStrip = menu,
                Visible = true
            };
            trayIcon.DoubleClick += delegate { OpenBrowser(); };

            var worker = new Thread(StartApplication);
            worker.IsBackground = true;
            worker.Start();
        }

        private void StartApplication()
        {
            try
            {
                if (ServerIsReady())
                {
                    OpenBrowser();
                    dispatcher.BeginInvoke(new Action(ExitThread));
                    return;
                }

                var appDirectory = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
                var entryPoint = Path.Combine(appDirectory, "app", "main.py");
                var requirements = Path.Combine(appDirectory, "requirements-ai.txt");
                if (!File.Exists(entryPoint) || !File.Exists(requirements))
                    throw new InvalidOperationException("Placez Karaoke Studio.exe à la racine du dossier de l'application.");

                var localData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                var environmentDirectory = Path.Combine(localData, "KaraokeStudio", "venv");
                var python = Path.Combine(environmentDirectory, "Scripts", "python.exe");
                if (!PythonIsReady(python))
                {
                    var answer = MessageBox.Show(
                        "Karaoke Studio doit installer ses composants IA lors du premier lancement. " +
                        "Cette opération nécessite une connexion Internet, plusieurs gigaoctets libres " +
                        "et peut prendre plusieurs minutes. Continuer ?",
                        "Première installation",
                        MessageBoxButtons.YesNo,
                        MessageBoxIcon.Information
                    );
                    if (answer != DialogResult.Yes || !InstallEnvironment(environmentDirectory, requirements))
                        throw new InvalidOperationException("L'installation n'a pas abouti. Relancez l'application pour réessayer.");
                }

                var startInfo = new ProcessStartInfo(python, JoinArguments(new[] {
                    "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"
                }));
                startInfo.WorkingDirectory = appDirectory;
                startInfo.UseShellExecute = false;
                startInfo.CreateNoWindow = true;
                startInfo.WindowStyle = ProcessWindowStyle.Hidden;
                startInfo.EnvironmentVariables["KARAOKE_PROJECTS_DIR"] = Path.Combine(localData, "KaraokeStudio", "data", "projects");
                startInfo.EnvironmentVariables["KARAOKE_OUTPUTS_DIR"] = Path.Combine(appDirectory, "Exports");
                serverProcess = Process.Start(startInfo);
                if (serverProcess == null) throw new InvalidOperationException("Impossible de démarrer le serveur local.");

                for (var attempt = 0; attempt < 90; attempt++)
                {
                    if (serverProcess.HasExited)
                        throw new InvalidOperationException("Le serveur local s'est arrêté pendant son démarrage.");
                    if (ServerIsReady())
                    {
                        trayIcon.ShowBalloonTip(2500, "Karaoke Studio", "L'application est prête.", ToolTipIcon.Info);
                        OpenBrowser();
                        return;
                    }
                    Thread.Sleep(500);
                }
                throw new TimeoutException("Le serveur local met trop de temps à démarrer.");
            }
            catch (Exception exception)
            {
                MessageBox.Show(exception.Message, "Karaoke Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
                dispatcher.BeginInvoke(new Action(ExitThread));
            }
        }

        private static bool PythonIsReady(string python)
        {
            return File.Exists(python) && Run(
                python,
                new[] {
                    "-c",
                    "import importlib.util,sys; names=['fastapi','uvicorn','demucs','whisperx','yt_dlp','qwen_asr']; sys.exit(0 if all(importlib.util.find_spec(name) for name in names) else 1)"
                },
                false
            ) == 0;
        }

        private static bool InstallEnvironment(string environmentDirectory, string requirements)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(environmentDirectory));
            var python = Path.Combine(environmentDirectory, "Scripts", "python.exe");
            if (!File.Exists(python) && Run("py", new[] { "-3.11", "-m", "venv", environmentDirectory }, true) != 0)
                return false;
            if (Run(python, new[] { "-m", "pip", "install", "--upgrade", "pip", "--use-feature", "truststore" }, true) != 0)
                return false;
            if (Run(python, new[] { "-m", "pip", "install", "-r", requirements }, true) != 0)
                return false;
            if (Run(python, new[] { "-m", "pip", "install", "--no-deps", "qwen-asr==0.0.6" }, true) != 0)
                return false;
            return PythonIsReady(python);
        }

        private static int Run(string executable, IEnumerable<string> arguments, bool visible)
        {
            try
            {
                var info = new ProcessStartInfo(executable, JoinArguments(arguments));
                info.UseShellExecute = false;
                info.CreateNoWindow = !visible;
                info.WindowStyle = visible ? ProcessWindowStyle.Normal : ProcessWindowStyle.Hidden;
                using (var process = Process.Start(info))
                {
                    if (process == null) return -1;
                    process.WaitForExit();
                    return process.ExitCode;
                }
            }
            catch
            {
                return -1;
            }
        }

        private static string JoinArguments(IEnumerable<string> arguments)
        {
            return string.Join(" ", arguments.Select(QuoteArgument).ToArray());
        }

        private static string QuoteArgument(string argument)
        {
            return "\"" + argument.Replace("\"", "\\\"") + "\"";
        }

        private static bool ServerIsReady()
        {
            try
            {
                var request = (HttpWebRequest)WebRequest.Create(AppUrl + "api/health");
                request.Timeout = 700;
                request.ReadWriteTimeout = 700;
                using (var response = (HttpWebResponse)request.GetResponse())
                    return (int)response.StatusCode >= 200 && (int)response.StatusCode < 300;
            }
            catch
            {
                return false;
            }
        }

        private static void OpenBrowser()
        {
            Process.Start(new ProcessStartInfo(AppUrl) { UseShellExecute = true });
        }

        protected override void ExitThreadCore()
        {
            trayIcon.Visible = false;
            trayIcon.Dispose();
            dispatcher.Dispose();
            if (serverProcess != null && !serverProcess.HasExited)
            {
                try { serverProcess.Kill(); }
                catch { }
            }
            base.ExitThreadCore();
        }
    }
}
