// The desktop window. It starts the program (workspace/app) without a console, shows its page, and
// stops everything when it is closed.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

class MainWindow : Form
{
    readonly string address = "http://127.0.0.1:" + Place.Port + "/";
    readonly WebView2 web = new WebView2();
    readonly Label words = new Label();
    readonly Button repair = new Button();
    readonly StringBuilder last = new StringBuilder();  // the last lines the program wrote
    readonly EventWaitHandle wake;
    Process engine;
    Group group;
    StreamWriter programLog;
    string next;           // the setup program to start after closing
    string nextArguments;
    bool closing;

    public MainWindow(EventWaitHandle wake)
    {
        this.wake = wake;
        Text = Place.Name;
        Icon = Look.Icon();
        BackColor = Look.Page;
        ForeColor = Look.Text;
        Font = new Font("Segoe UI", 11F);
        MinimumSize = new Size(480, 480);
        StartPosition = FormStartPosition.CenterScreen;
        Size = new Size(1320, 880);
        RestorePlace();
        words.Text = "Starting";
        words.Dock = DockStyle.Fill;
        words.TextAlign = ContentAlignment.MiddleCenter;
        words.Padding = new Padding(40);
        repair.Text = "Open setup";
        repair.Dock = DockStyle.Bottom;
        repair.Height = 48;
        repair.Visible = false;
        repair.FlatStyle = FlatStyle.Flat;
        repair.Click += delegate { StartAfterClosing(Place.Setup, "--change"); };
        web.Dock = DockStyle.Fill;
        web.Visible = false;
        web.DefaultBackgroundColor = Look.Page;
        Controls.Add(web);
        Controls.Add(words);
        Controls.Add(repair);
        Look.TitleBar(this);
        ThreadPool.RegisterWaitForSingleObject(wake, delegate { BeginInvoke((Action)ComeForward); }, null, -1, false);
        Shown += async delegate { await Begin(); };
        FormClosing += Closing_;
    }

    async Task Begin()
    {
        try
        {
            if (!await Task.Run(() => Answers() != null)) StartEngine();
            var ready = Task.Run(() => WaitForEngine());
            var options = new CoreWebView2EnvironmentOptions();
            // The graphics card is needed for the models. The page is simple enough for the processor.
            options.AdditionalBrowserArguments = "--disable-gpu --disable-background-networking";
            var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Place.Home, "window"), options);
            await web.EnsureCoreWebView2Async(environment);
            Prepare(web.CoreWebView2);
            if (!await ready) { Fail("The program did not start."); return; }
            web.CoreWebView2.Navigate(address);
            web.Visible = true;
            words.Visible = false;
            web.Focus();
            if (engine != null) { engine.EnableRaisingEvents = true; engine.Exited += delegate { Lost(); }; }
        }
        catch (WebView2RuntimeNotFoundException) { Fail("Microsoft Edge WebView2 is missing. The setup program can add it."); }
        catch (Exception e) { Fail(e.Message); }
    }

    void Prepare(CoreWebView2 core)
    {
        var s = core.Settings;
        s.AreDevToolsEnabled = false;
        s.IsStatusBarEnabled = false;
        s.IsGeneralAutofillEnabled = false;
        s.IsPasswordAutosaveEnabled = false;
        s.AreHostObjectsAllowed = false;
        core.PermissionRequested += (o, e) => { e.State = CoreWebView2PermissionState.Deny; };
        core.NavigationStarting += (o, e) => { if (!IsOwn(e.Uri)) { e.Cancel = true; OpenOutside(e.Uri); } };
        core.NewWindowRequested += (o, e) => { e.Handled = true; OpenOutside(e.Uri); };
        core.ProcessFailed += (o, e) =>
        {
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) core.Reload();
        };
        core.WebMessageReceived += (o, e) =>
        {
            if (!IsOwn(e.Source)) return;
            string what = e.TryGetWebMessageAsString();
            if (what == "setup") StartAfterClosing(Place.Setup, "--change");
            if (what == "update")
                StartAfterClosing(Path.Combine(Place.Home, "update", "LocalWorkshop8GB-Setup.exe"), "--update");
        };
    }

    bool IsOwn(string uri) { return uri.StartsWith(address, StringComparison.Ordinal); }

    static void OpenOutside(string uri)
    {
        Uri u;
        if (Uri.TryCreate(uri, UriKind.Absolute, out u) && (u.Scheme == "http" || u.Scheme == "https"))
            Process.Start(u.AbsoluteUri);
    }

    // the program behind the page

    void StartEngine()
    {
        string python = Path.Combine(Place.Home, "app", "env", "Scripts", "python.exe");
        string folder = Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "workspace");
        if (!File.Exists(python)) throw new Exception("The program is not completely installed yet.");
        // The invisible console is passed on to Ollama and the others, so that no windows appear.
        var info = new ProcessStartInfo(python, "-u -m app --window");
        info.WorkingDirectory = folder;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardInput = true;  // closing it asks the program to end
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        info.StandardOutputEncoding = info.StandardErrorEncoding = Encoding.UTF8;
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        info.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        programLog = new StreamWriter(Place.Log("program.log"), false, new UTF8Encoding(false));
        programLog.AutoFlush = true;
        DataReceivedEventHandler keep = (o, e) =>
        {
            if (e.Data == null) return;
            if (e.Data.StartsWith("@@done\t")) { Later(e.Data.Split('\t')); return; }
            lock (last)
            {
                if (programLog != null) { try { programLog.WriteLine(e.Data); } catch (ObjectDisposedException) { } }
                last.AppendLine(e.Data);
                if (last.Length > 3000) last.Remove(0, last.Length - 2000);
            }
        };
        engine = Process.Start(info);
        group = new Group();
        group.Add(engine);
        engine.OutputDataReceived += keep;
        engine.ErrorDataReceived += keep;
        engine.BeginOutputReadLine();
        engine.BeginErrorReadLine();
    }

    string Answers()
    {
        try
        {
            var r = (HttpWebRequest)WebRequest.Create(address + "api/status");
            r.Proxy = null;
            r.Timeout = 5000;
            using (var a = r.GetResponse())
            using (var t = new StreamReader(a.GetResponseStream()))
            {
                string text = t.ReadToEnd();
                return text.Contains("\"renamed\"") ? text : null;
            }
        }
        catch (WebException) { return null; }
    }

    bool WaitForEngine()
    {
        for (int i = 0; i < 300; i++)
        {
            if (Answers() != null) return true;
            if (engine == null || engine.HasExited) return false;
            Thread.Sleep(200);
        }
        return false;
    }

    void Fail(string what)
    {
        string more;
        lock (last) more = last.ToString().Trim();
        web.Visible = false;
        words.Visible = repair.Visible = true;
        words.ForeColor = Look.Bad;
        words.Text = what + (more.Length > 0 ? "\n\n" + more : "");
    }

    void Lost()
    {
        if (closing || IsDisposed) return;
        BeginInvoke((Action)(() => { if (!closing) Fail("The program stopped unexpectedly. Close this window and start it again."); }));
    }

    // a message from Windows when a video is ready (engine.py prints the line)

    [DllImport("user32.dll")] static extern bool FlashWindow(IntPtr window, bool invert);
    readonly NotifyIcon tray = new NotifyIcon();
    string about;  // the conversation of the last message

    void Later(string[] line) { if (IsHandleCreated && line.Length == 4) BeginInvoke((Action)(() => Notify(line))); }

    void Notify(string[] line)
    {
        if (closing || ActiveForm == this) return;  // the user sees it anyway
        about = line[1];
        if (tray.Icon == null)
        {
            tray.Icon = Look.Icon();
            tray.Text = Place.Name;
            tray.BalloonTipClicked += delegate { ShowConversation(); };
            tray.BalloonTipShown += delegate
            {
                File.WriteAllText(Place.Log("message.log"), DateTime.Now.ToString("s") + " Windows showed a message\r\n");
            };
            tray.Click += delegate { ShowConversation(); };
            Activated += delegate { tray.Visible = false; };
        }
        tray.Visible = true;
        string title = line[3].Length > 60 ? line[3].Substring(0, 57) + "..." : line[3];
        tray.ShowBalloonTip(10000, line[2], title.Length > 0 ? title : Place.Name, ToolTipIcon.None);
        FlashWindow(Handle, true);
    }

    void ShowConversation()
    {
        ComeForward();
        if (web.CoreWebView2 != null) web.CoreWebView2.PostWebMessageAsString("open:" + about);
    }

    // the window

    void ComeForward()
    {
        if (closing) return;
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate();
    }

    void StartAfterClosing(string file, string arguments)
    {
        if (!File.Exists(file)) { MessageBox.Show(this, file + " is missing.", Text); return; }
        next = file;
        nextArguments = arguments;
        Close();
        if (!closing) next = null;  // the user chose to stay
    }

    void Closing_(object sender, FormClosingEventArgs e)
    {
        if (closing) return;
        if (e.CloseReason == CloseReason.UserClosing && engine != null && !engine.HasExited)
        {
            string status = Answers();
            if (status != null && status.Contains("\"working\":true") && MessageBox.Show(this,
                "Something is still being worked on. Close anyway?\n\nDiscussions and files can be continued later.",
                Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            {
                e.Cancel = true;
                return;
            }
        }
        closing = true;
        tray.Dispose();
        SavePlace();
        Hide();
        if (engine != null)
        {
            try { engine.StandardInput.Close(); } catch (IOException) { }
            engine.WaitForExit(15000);
            group.Dispose();  // ends whatever is left
        }
        lock (last)
        {
            if (programLog != null) { programLog.Dispose(); programLog = null; }
        }
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        base.OnFormClosed(e);
        if (next != null) Process.Start(new ProcessStartInfo(next, nextArguments) { UseShellExecute = false });
    }

    static string PlaceFile { get { return Path.Combine(Place.Home, "window", "place.txt"); } }

    void RestorePlace()
    {
        try
        {
            string[] n = File.ReadAllText(PlaceFile).Split(',');
            var r = new Rectangle(int.Parse(n[0]), int.Parse(n[1]), int.Parse(n[2]), int.Parse(n[3]));
            if (Screen.GetWorkingArea(r).Contains(r.X + r.Width / 2, r.Y + 20))
            {
                StartPosition = FormStartPosition.Manual;
                Bounds = r;
            }
            if (n[4] == "1") WindowState = FormWindowState.Maximized;
        }
        catch (Exception) { }  // the first start, or an unreadable file
    }

    void SavePlace()
    {
        try
        {
            var r = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            Directory.CreateDirectory(Path.GetDirectoryName(PlaceFile));
            File.WriteAllText(PlaceFile, string.Join(",", r.X, r.Y, r.Width, r.Height,
                WindowState == FormWindowState.Maximized ? 1 : 0));
        }
        catch (IOException) { }
    }

    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool first;
        using (var running = new Mutex(false, Place.RunningName, out first))
        using (var wake = new EventWaitHandle(false, EventResetMode.AutoReset, Place.RunningName + "-wake"))
        {
            if (first) Application.Run(new MainWindow(wake));
            else wake.Set();  // show the window that is already open
        }
    }
}
