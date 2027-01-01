// The setup program: one file that contains the whole program (as program.zip).
//   (nothing)     install, or repair and change an installation
//   --change      add or remove models (started by the desktop window)
//   --update      replace the program with the version in this file, then start it
//   --uninstall   remove the program
// What has to be installed is decided by workspace/setup_env.py. This is only its window, and gets
// Python for it first. Everything is for the current user; no administrator rights are needed.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;
using Data = System.Collections.Generic.Dictionary<string, object>;

class Problem : Exception { public Problem(string text) : base(text) { } }

/// The work, without a window.
class Work
{
    public Action<string> Say = delegate { };                // what is being done
    public Action<string, double, double> Bar = delegate { }; // one download: name, done, total
    public Group Group = new Group();
    public bool Stopped;
    const string RegistryKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\LocalAIWorkshop";
    const string WebView = @"\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    static string Workspace { get { return Path.Combine(Place.Program, "workspace"); } }
    static string OwnUv { get { return Path.Combine(Place.Home, "tools", "uv", "uv.exe"); } }

    public static Data Json(string text)
    {
        return new JavaScriptSerializer { MaxJsonLength = 10000000 }.Deserialize<Data>(text);
    }
    public static Data Manifest()
    {
        return Json(File.ReadAllText(Path.Combine(Workspace, "manifest.json"), Encoding.UTF8));
    }
    static Stream Payload() { return Assembly.GetExecutingAssembly().GetManifestResourceStream("program.zip"); }

    /// Put the program from this file in place. Conversations, models and settings are elsewhere.
    public void PlaceProgram()
    {
        Say("Copying the program");
        if (!Place.WindowClosed(20000)) throw new Problem(Place.Name + " is still open. Close it and try again.");
        string fresh = Place.Program + "-new", old = Place.Program + "-old";
        Delete(fresh);
        Delete(old);
        using (var stream = Payload())
        using (var zip = new ZipArchive(stream)) zip.ExtractToDirectory(fresh);
        File.Copy(Application.ExecutablePath, Path.Combine(fresh, "Setup.exe"));
        for (int i = 0; ; i++)
        {
            try
            {
                if (Directory.Exists(Place.Program)) Directory.Move(Place.Program, old);
                break;
            }
            catch (IOException)  // a file is still open for a moment after closing
            {
                if (i > 20) throw new Problem("The program folder is in use. Close " + Place.Name + " and try again.");
                Thread.Sleep(500);
            }
        }
        try { Directory.Move(fresh, Place.Program); }
        catch (IOException)
        {
            if (Directory.Exists(old)) Directory.Move(old, Place.Program);  // never leave nothing behind
            throw;
        }
        Delete(old);
    }

    /// Directory.Delete stops at the folder links that uv makes. A link is removed, never what it points to.
    static void Delete(string folder)
    {
        var d = new DirectoryInfo(folder);
        if (!d.Exists) return;
        if ((d.Attributes & FileAttributes.ReparsePoint) == 0)
        {
            try
            {
                foreach (var f in d.GetFiles())
                {
                    if (f.IsReadOnly) f.IsReadOnly = false;
                    f.Delete();
                }
                foreach (var sub in d.GetDirectories()) Delete(sub.FullName);
            }
            catch (PathTooLongException)  // left by a cancelled installation for AMD cards; rd does not follow links
            {
                var rd = new ProcessStartInfo("cmd.exe", "/c rd /s /q \"\\\\?\\" + d.FullName + "\"");
                rd.UseShellExecute = false;
                rd.CreateNoWindow = true;
                using (var p = Process.Start(rd)) p.WaitForExit();
                return;
            }
        }
        Directory.Delete(folder, false);
    }

    static string FindUv()
    {
        var places = new List<string> { OwnUv };
        foreach (string p in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
            if (p.Trim().Length > 0 && p.IndexOfAny(Path.GetInvalidPathChars()) < 0) places.Add(Path.Combine(p.Trim(), "uv.exe"));
        return places.FirstOrDefault(File.Exists);
    }

    /// uv is a small tool that finds or installs the right Python without touching any other.
    public void GetPython()
    {
        if (FindUv() != null) return;
        Say("Getting Python");
        var uv = (Data)((Data)Manifest()["runtime"])["uv"];
        string zip = Path.Combine(Place.Home, "downloads", "uv.zip");
        Download((string)uv["url"], zip, (string)uv["sha256"]);
        Delete(Path.GetDirectoryName(OwnUv));
        ZipFile.ExtractToDirectory(zip, Path.GetDirectoryName(OwnUv));
        File.Delete(zip);
    }

    void Download(string url, string path, string sha256)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        using (var web = new WebClient())
        {
            web.Headers["User-Agent"] = "LocalAIWorkshop";
            try { web.DownloadFile(url, path); }
            catch (WebException e) { throw new Problem("The download failed. Is the internet connection working?\n" + e.Message); }
        }
        if (sha256 == null) return;
        using (var stream = File.OpenRead(path))
        using (var sha = SHA256.Create())
            if (BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant() == sha256) return;
        File.Delete(path);
        throw new Problem("A downloaded file was damaged. Try again.");
    }

    public static bool HasWebView()
    {
        foreach (string root in new[] { @"HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node", @"HKEY_CURRENT_USER\Software" })
        {
            var version = Registry.GetValue(root + WebView, "pv", null) as string;
            if (!string.IsNullOrEmpty(version) && version != "0.0.0.0") return true;
        }
        return false;
    }

    /// Part of Windows 11 and of most Windows 10 computers.
    public void GetWebView()
    {
        if (HasWebView()) return;
        Say("Microsoft Edge WebView2");
        string file = Path.Combine(Place.Home, "downloads", "webview2.exe");
        Download("https://go.microsoft.com/fwlink/p/?LinkId=2124703", file, null);
        // Its content changes, so Microsoft's signature is checked instead of a checksum.
        string test = "$s = Get-AuthenticodeSignature -LiteralPath '" + file.Replace("'", "''") + "'; if ($s.Status -eq 'Valid' -and "
            + "$s.SignerCertificate.Subject -match 'O=Microsoft Corporation') { exit 0 }; exit 1";
        if (Run("powershell.exe", "-NoProfile -Command \"" + test + "\"", null) != 0)
            throw new Problem("The file for Microsoft Edge WebView2 is not signed by Microsoft.");
        Run(file, "/silent /install", null);
        File.Delete(file);
        if (!HasWebView()) throw new Problem("Microsoft Edge WebView2 could not be installed.");
    }

    int Run(string file, string arguments, Action<string> line)
    {
        var info = new ProcessStartInfo(file, arguments);
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = info.RedirectStandardError = true;
        info.StandardOutputEncoding = info.StandardErrorEncoding = Encoding.UTF8;
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        info.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        info.EnvironmentVariables["UV_PYTHON_INSTALL_DIR"] = Path.Combine(Place.Home, "tools", "python");
        info.EnvironmentVariables["UV_CACHE_DIR"] = Path.Combine(Place.Home, "tools", "uv-cache");
        using (var log = new StreamWriter(Place.Log("setup-window.log"), true, new UTF8Encoding(false)))
        using (var p = new Process { StartInfo = info })
        {
            DataReceivedEventHandler read = (o, e) =>
            {
                if (string.IsNullOrWhiteSpace(e.Data)) return;
                if (e.Data.StartsWith("@@")) { if (line != null) line(e.Data.Substring(2)); }
                else lock (log) log.WriteLine(e.Data);
            };
            p.OutputDataReceived += read;
            p.ErrorDataReceived += read;
            p.Start();
            Group.Add(p);
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            p.WaitForExit();
            return p.ExitCode;
        }
    }

    /// Runs setup_env.py and returns its report about this computer.
    public Data Python(string arguments)
    {
        Data report = null;
        string problem = null;
        string script = Path.Combine(Workspace, "setup_env.py");
        int code = Run(FindUv(), "run --no-project --no-config --python " + ((Data)Manifest()["runtime"])["python_version"]
            + " \"" + script + "\" --progress " + arguments, text =>
        {
            var d = Json(text);
            if (d.ContainsKey("report")) report = (Data)d["report"];
            else if (d.ContainsKey("problem")) problem = (string)d["problem"];
            else if (d.ContainsKey("step")) Say(d["step"] + "\t" + d["number"] + "\t" + d["of"]);
            else if (d.ContainsKey("name")) Bar((string)d["name"], Convert.ToDouble(d["done"]), Convert.ToDouble(d["total"]));
        });
        if (Stopped) throw new Problem("Setup was stopped. Start it again to continue; finished downloads are kept.");
        if (problem != null) throw new Problem(problem);
        if (report == null)
            throw new Problem("Setup could not be completed (code " + code + "). Details are in " + Place.Log("setup-window.log"));
        return report;
    }

    public void Stop() { Stopped = true; Group.End(); }

    // Windows: Start menu, desktop, and the list of installed apps

    static string Link(Environment.SpecialFolder folder)
    {
        return Path.Combine(Environment.GetFolderPath(folder), Place.Name + ".lnk");
    }

    public static void Register(bool desktop)
    {
        Shortcut(Link(Environment.SpecialFolder.Programs));
        if (desktop) Shortcut(Link(Environment.SpecialFolder.DesktopDirectory));
        using (var k = Registry.CurrentUser.CreateSubKey(RegistryKey + (Place.Testing ? "-test" : "")))
        {
            k.SetValue("DisplayName", Place.Name);
            k.SetValue("DisplayVersion", (string)((Data)Manifest()["app"])["version"]);
            k.SetValue("Publisher", "Local AI Workshop");
            k.SetValue("DisplayIcon", Place.App);
            k.SetValue("InstallLocation", Place.Program);
            k.SetValue("UninstallString", "\"" + Place.Setup + "\" --uninstall");
            k.SetValue("ModifyPath", "\"" + Place.Setup + "\" --change");
            k.SetValue("NoRepair", 1);
        }
    }

    static void Shortcut(string path)
    {
        object shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        object link = shell.GetType().InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { path });
        Action<string, string> set = (name, value) =>
            link.GetType().InvokeMember(name, BindingFlags.SetProperty, null, link, new object[] { value });
        set("TargetPath", Place.App);
        set("WorkingDirectory", Place.Program);
        set("Description", "Chat, documents, pictures and videos with models on this computer");
        link.GetType().InvokeMember("Save", BindingFlags.InvokeMethod, null, link, null);
    }

    public void Uninstall(bool models, bool conversations)
    {
        if (!Place.WindowClosed(1000)) throw new Problem(Place.Name + " is still open. Close it and try again.");
        if (models && FindUv() != null && Directory.Exists(Workspace))
        {
            Say("Deleting the models");
            var m = Manifest();
            var ids = ((System.Collections.IEnumerable)m["models"]).Cast<Data>()
                .Concat(((System.Collections.IEnumerable)m["media_models"]).Cast<Data>()).Select(x => (string)x["id"]);
            Python("--remove \"" + string.Join(",", ids) + "\"");
        }
        Say("Deleting the program");
        // Only what this program made, by name. Anything else in the folder is not touched.
        foreach (string name in new[] { "program", "program-new", "program-old", "app", "pdf", "comfyui", "ollama", "ollama-new",
            "downloads", "update", "window", "logs", @"tools\python", @"tools\uv", @"tools\uv-cache" })
            Delete(Path.Combine(Place.Home, name));
        if (models) Delete(Path.Combine(Place.Home, "models"));
        if (conversations) Delete(Path.Combine(Place.Home, "data"));
        foreach (string path in new[] { Path.Combine(Place.Home, "tools"), Place.Home })
            if (Directory.Exists(path) && !Directory.EnumerateFileSystemEntries(path).Any()) Directory.Delete(path);
        File.Delete(Link(Environment.SpecialFolder.Programs));
        File.Delete(Link(Environment.SpecialFolder.DesktopDirectory));
        Registry.CurrentUser.DeleteSubKeyTree(RegistryKey + (Place.Testing ? "-test" : ""), false);
    }
}

class Row
{
    public string Id, Name, Kind;
    public double Size;
    public bool Installed, Ready;  // on this computer; and exactly the file that is wanted
    public CheckBox Box;
}

class SetupWindow : Form
{
    readonly string mode;
    readonly Work work = new Work();
    readonly Label title = new Label(), text = new Label(), detail = new Label(), sum = new Label();
    readonly Panel body = new Panel();
    readonly ProgressBar bar = new ProgressBar();
    readonly Button main = new Button(), other = new Button();
    readonly CheckBox first = new CheckBox(), second = new CheckBox();
    readonly List<Row> rows = new List<Row>();
    HashSet<string> known, had;  // before an update: all models of the old version, and the installed ones
    double free, extra;
    Action onMain, onOther;
    bool busy;
    string name = "";
    DateTime since;
    double sinceDone;

    public SetupWindow(string mode)
    {
        this.mode = mode;
        Text = Place.Name + " setup";
        Icon = Look.Icon();
        Font = new Font("Segoe UI", 10F);
        BackColor = Look.Page;
        ForeColor = Look.Text;
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96F, 96F);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(700, 640);

        var foot = new Panel { Dock = DockStyle.Bottom, Height = 68, BackColor = Look.Side };
        Style(main, true);
        Style(other, false);
        main.SetBounds(520, 15, 156, 38);
        other.SetBounds(356, 15, 156, 38);
        main.Click += delegate { onMain(); };
        other.Click += delegate { onOther(); };
        sum.SetBounds(24, 8, 326, 52);
        sum.TextAlign = ContentAlignment.MiddleLeft;
        sum.ForeColor = Look.Quiet;
        foot.Controls.AddRange(new Control[] { sum, other, main });

        title.Font = new Font("Segoe UI Semibold", 17F);
        title.SetBounds(24, 20, 652, 38);
        text.SetBounds(26, 62, 650, 66);
        text.ForeColor = Look.Quiet;
        body.SetBounds(26, 132, 650, 426);
        body.AutoScroll = true;
        bar.SetBounds(26, 146, 650, 10);
        bar.Style = ProgressBarStyle.Marquee;
        detail.SetBounds(26, 166, 650, 260);
        detail.ForeColor = Look.Quiet;
        first.SetBounds(28, 146, 640, 30);
        second.SetBounds(28, 182, 640, 30);
        Controls.AddRange(new Control[] { title, text, bar, detail, first, second, body, foot });
        Look.TitleBar(this);
        Look.ScrollBars(body);
        FormClosing += delegate(object o, FormClosingEventArgs e)
        {
            if (busy && !work.Stopped)
            {
                e.Cancel = true;
                AskStop();
            }
        };
        work.Say = s => Later(() => Step(s));
        work.Bar = (n, done, total) => Later(() => Progress(n, done, total));
        Shown += delegate { Begin(); };
    }

    void Style(Button b, bool strong)
    {
        b.FlatStyle = FlatStyle.Flat;
        b.BackColor = strong ? Look.Action : Look.Page;
        b.ForeColor = strong ? Look.OnAction : Look.Text;
        b.FlatAppearance.BorderColor = strong ? Look.Action : Look.Line;
    }

    void Later(Action a) { if (IsHandleCreated && !IsDisposed) BeginInvoke(a); }

    void Page(string head, string words, string mainText, Action mainWork, string otherText, Action otherWork)
    {
        title.Text = head;
        text.Text = words;
        text.ForeColor = Look.Quiet;
        main.Visible = mainText != null;
        main.Enabled = true;
        main.Text = mainText;
        onMain = mainWork;
        other.Visible = otherText != null;
        other.Text = otherText;
        onOther = otherWork;
        sum.Text = "";
        body.Visible = bar.Visible = detail.Visible = first.Visible = second.Visible = false;
        body.Top = text.Top + (int)(48 * body.Width / 650F);
        body.Height = main.Parent.Top - body.Top - 8;
        if (main.Visible) main.Focus();
    }

    // the pages

    void Begin()
    {
        if (mode == "--uninstall") AskUninstall();
        else if (mode == "--update") Update_();
        else if (mode == "--change") Check(false);
        else Page("Set up " + Place.Name,
            "Chat, documents, discussions, pictures and videos with AI models that run on this computer only.\n"
            + "First this computer is checked. Then you choose the models. What is already here is used.",
            "Check this computer", () => Check(true), "Cancel", Close);
        if (mode == "")
        {
            detail.Text = "Needed: an NVIDIA or AMD graphics card with 8 GB, 32 GB of memory, and 30 to 80 GB of disk space, "
                + "depending on the models.\n\nThe program goes to " + Place.Program
                + ".\nNo administrator rights are needed, and other programs are not changed.\n\n"
                + "For the check, the program and a small Python (about 60 MB) are put there.";
            detail.Visible = true;
        }
    }

    async void Check(bool place)
    {
        Data report = null;
        await Do("Checking this computer", () =>
        {
            if (!Place.WindowClosed(20000)) throw new Problem(Place.Name + " is still open. Close it and try again.");
            if (place) work.PlaceProgram();
            work.GetPython();
            work.Say("Looking at what is installed");
            report = work.Python("");
        }, () => Choose(report), () => Check(place));
    }

    void Choose(Data r)
    {
        bool fresh = mode == "", update = mode == "--update";
        Page(update ? "This version has new models" : fresh ? "Choose the models" : "Add or remove models",
            update ? "The ones that are ticked are added. Your other models stay as they are."
                : fresh ? "The suggested ones are ticked. You can add or remove models later."
                : "Tick what you want to have. Unticked models are deleted from this computer.",
            update ? "Continue" : fresh ? "Install" : "Apply", Install,
            update ? "Skip new models" : "Cancel", update ? (Action)(() => KeepModels(r)) : Close);
        var gpu = r["gpu"] as Data;
        var problems = ((System.Collections.IEnumerable)r["problems"]).Cast<string>();
        string card = problems.FirstOrDefault(p => p.Contains("graphics card"));
        text.Text = (gpu == null ? "" : gpu["name"] + ". ") + (card != null ? card + "\n" : "") + text.Text;
        if (card != null) text.ForeColor = Look.Bad;
        if (r.ContainsKey("note") && r["note"] != null) text.Text += "\n" + r["note"];
        int minH = (int)(44 * body.Width / 650F);
        int textH = Math.Max(minH, text.GetPreferredSize(new Size(text.Width, 0)).Height + 4);
        text.Height = textH;
        body.Top = text.Top + textH + 6;
        body.Height = main.Parent.Top - body.Top - 8;
        free = Convert.ToDouble(r["disk_free_gb"]);
        var runtime = (Data)Work.Manifest()["runtime"];
        extra = 0;
        var ready = (Data)r["environments"];
        if (!(bool)ready["app"]) extra += 0.1;
        if (!(bool)ready["pdf"]) extra += 1.5;
        if (problems.Any(p => p.StartsWith("Ollama "))) extra += Convert.ToDouble(((Data)runtime["ollama"])["download_gb"]);
        comfy = r["comfyui"] == null ? Convert.ToDouble(((Data)runtime["comfyui"])["download_gb"]) : 0;
        rows.Clear();
        body.Controls.Clear();
        int y = 0;
        var all = ((System.Collections.IEnumerable)r["models"]).Cast<Data>().ToList();
        // On a first installation the suggestions count, later what is really there.
        bool nothing = !all.Any(m => (string)m["state"] == "installed");
        var pictures = ((System.Collections.IEnumerable)r["media"]).Cast<Data>().ToList();
        if (update)
        {
            Heading("New in this version", ref y);
            foreach (var m in all.Concat(pictures).Where(IsNew)) AddRow(m, true, ref y);
        }
        Heading("Chat and documents", ref y);
        foreach (var m in all.Where(m => !IsNew(m))) AddRow(m, nothing || fresh, ref y);
        Heading("Pictures and videos", ref y);
        foreach (var m in pictures.Where(m => !IsNew(m))) AddRow(m, nothing || fresh, ref y);
        body.Visible = true;
        Count();
    }
    double comfy;

    void Heading(string words, ref int y)
    {
        body.Controls.Add(new Label { Text = words, Font = new Font(Font, FontStyle.Bold),
            Bounds = Scaled(0, y + 4, 400, 24) });
        y += 30;
    }

    Rectangle Scaled(int x, int y, int w, int h)
    {
        float f = body.Width / 650F;
        return new Rectangle((int)(x * f), (int)(y * f), (int)(w * f), (int)(h * f));
    }

    void AddRow(Data m, bool suggest, ref int y)
    {
        var row = new Row { Id = (string)m["id"], Name = (string)m["name"], Kind = (string)m["kind"],
            Size = Convert.ToDouble(m["download_gb"]), Installed = OnDisk(m), Ready = (string)m["state"] == "installed" };
        bool isNew = IsNew(m);
        bool wanted = row.Installed || had != null && had.Contains(row.Id) || (known == null ? suggest : isNew) && (!(bool)m["optional"] || (bool)m["default_install"]);
        row.Box = new CheckBox { Text = row.Name, Checked = wanted, Bounds = Scaled(2, y, 480, 24) };
        row.Box.CheckedChanged += delegate { Count(); };
        string license = (string)m["license"];
        var note = new Label { Text = m["good_for"] + ". License: " + license + ".", ForeColor = Look.Quiet,
            Font = new Font("Segoe UI", 8.75F), Bounds = Scaled(21, y + 23, 600, 20), AutoEllipsis = true };
        var size = new Label { Text = row.Ready ? "installed" : row.Size.ToString("0.0") + " GB", ForeColor = Look.Quiet,
            TextAlign = ContentAlignment.TopRight, Bounds = Scaled(490, y + 2, 132, 22) };
        body.Controls.AddRange(new Control[] { row.Box, note, size });
        rows.Add(row);
        y += 47;
    }

    void Count()
    {
        var wanted = rows.Where(r => r.Box.Checked).ToList();
        double load = extra + wanted.Where(r => !r.Ready).Sum(r => r.Size);
        if (wanted.Any(r => r.Kind != "text")) load += comfy;
        double most = wanted.Where(r => !r.Ready).Select(r => r.Size).DefaultIfEmpty(0).Max();
        bool room = load + most + 3 < free;  // a download and the finished copy exist at the same time
        bool chat = wanted.Any(r => r.Kind == "text");
        sum.Text = !chat ? "Choose at least one model for chat." : load < 0.05 ? "Nothing to download."
            : "To download: " + load.ToString("0.0") + " GB\nFree on this disk: " + free.ToString("0") + " GB";
        sum.ForeColor = room && chat ? Look.Quiet : Look.Bad;
        main.Enabled = room && chat;
    }

    async void Install()
    {
        bool updating = mode == "--update";
        var gone = rows.Where(r => r.Installed && !r.Box.Checked).ToList();
        if (gone.Count > 0 && MessageBox.Show(this, "Delete these models from this computer?\n\n"
            + string.Join("\n", gone.Select(r => r.Name)) + "\n\nThey can be downloaded again later.", Text,
            MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
        string arguments = "--choose \"" + string.Join(",", rows.Where(r => r.Box.Checked).Select(r => r.Id)) + "\""
            + (gone.Count > 0 ? " --remove \"" + string.Join(",", gone.Select(r => r.Id)) + "\"" : "");
        await Do(updating ? "Updating " + Place.Name : "Installing", () => Apply(arguments),
            updating ? (Action)StartProgram : Done, Install);
    }

    void Done()
    {
        Page(mode == "--change" ? "The models are ready" : Place.Name + " is ready",
            "You find it in the Start menu. This setup can be opened again from the list of installed apps in Windows, "
            + "or with \"Add or remove models\" in the program.",
            "Start", () => { if (first.Checked) Work.Register(true); StartProgram(); }, "Close",
            () => { if (first.Checked) Work.Register(true); Close(); });
        first.Text = "Also put it on the desktop";
        first.Checked = false;
        first.Visible = mode != "--change";
    }

    void StartProgram()
    {
        Process.Start(new ProcessStartInfo(Place.App) { UseShellExecute = false });
        Close();
    }

    async void Update_()
    {
        Data r = null;
        await Do("Updating " + Place.Name, () =>
        {
            RememberModels();
            work.PlaceProgram();
            work.GetPython();
            work.Say("Looking at what is installed");
            r = work.Python("");
        }, () =>
        {
            // Changed models are fetched again. New ones are offered, with their size.
            if (Models(r).Any(m => !known.Contains((string)m["id"]))) Choose(r);
            else KeepModels(r);
        }, Update_);
    }

    static IEnumerable<Data> Models(Data report)
    {
        return ((System.Collections.IEnumerable)report["models"]).Cast<Data>()
            .Concat(((System.Collections.IEnumerable)report["media"]).Cast<Data>());
    }
    bool IsNew(Data m) { return known != null && !known.Contains((string)m["id"]); }
    static bool OnDisk(Data m)
    {
        return !((string)m["state"]).StartsWith("missing") && !((string)m["state"]).StartsWith("unknown");
    }

    static string Before { get { return Path.Combine(Place.Home, "update", "models-before.json"); } }

    /// The old version knows best what is installed. Kept in a file, in case this is interrupted.
    void RememberModels()
    {
        if (!File.Exists(Before))
        {
            if (!Directory.Exists(Place.Program))
            {
                known = new HashSet<string>();
                had = new HashSet<string>();
                return;
            }
            if (!Place.WindowClosed(20000)) throw new Problem(Place.Name + " is still open. Close it and try again.");
            work.GetPython();
            work.Say("Looking at what is installed");
            var all = Models(work.Python("")).ToList();
            Directory.CreateDirectory(Path.GetDirectoryName(Before));
            File.WriteAllText(Before, new JavaScriptSerializer().Serialize(new Dictionary<string, object> {
                { "known", all.Select(m => (string)m["id"]).ToArray() },
                { "had", all.Where(OnDisk).Select(m => (string)m["id"]).ToArray() } }));
        }
        var saved = Work.Json(File.ReadAllText(Before));
        known = new HashSet<string>(((System.Collections.IEnumerable)saved["known"]).Cast<string>());
        had = new HashSet<string>(((System.Collections.IEnumerable)saved["had"]).Cast<string>());
    }

    async void KeepModels(Data r)
    {
        var ids = Models(r).Where(m => had.Contains((string)m["id"]) || OnDisk(m)).Select(m => (string)m["id"]).ToList();
        await Do("Updating " + Place.Name, () => Apply("--choose \"" + string.Join(",", ids) + "\""), StartProgram, () => KeepModels(r));
    }

    void Apply(string arguments)
    {
        work.GetWebView();
        work.Python(arguments);
        Work.Register(false);
        if (File.Exists(Before)) File.Delete(Before);
    }

    void AskUninstall()
    {
        Page("Remove " + Place.Name, "The program and the parts it installed are deleted. Ollama and Python that were here before stay.",
            "Remove", async () =>
            {
                bool models = first.Checked, talks = second.Checked;
                await Do("Removing", () => work.Uninstall(models, talks), () =>
                    Page("Removed", (models ? "" : "The downloaded models were kept. ")
                        + (talks ? "" : "Your conversations were kept in " + Path.Combine(Place.Home, "data") + "."),
                        "Close", Close, null, null), AskUninstall);
            }, "Cancel", Close);
        first.Text = "Also delete the downloaded models";
        second.Text = "Also delete all conversations and files. This cannot be undone.";
        first.Checked = second.Checked = false;
        first.Visible = second.Visible = true;
    }

    // running work

    async Task Do(string head, Action what, Action then, Action again)
    {
        Page(head, "", null, null, "Stop", AskStop);
        bar.Style = ProgressBarStyle.Marquee;
        detail.Text = "";
        bar.Visible = detail.Visible = true;
        name = "";
        busy = true;
        Exception problem = null;
        await Task.Run(() => { try { what(); } catch (Exception e) { problem = e; } });
        busy = false;
        if (work.Stopped) { Close(); return; }
        if (problem == null) { then(); return; }
        File.AppendAllText(Place.Log("setup-window.log"), problem + "\r\n");
        Page("Setup is not finished", problem is Problem ? problem.Message : "Unexpected error: " + problem.Message,
            "Try again", again, "Close", Close);
        text.ForeColor = Look.Bad;
        detail.Text = "Finished steps and downloads are kept.\n\nDetails: " + Place.Log("setup-window.log");
        detail.Visible = true;
    }

    void AskStop()
    {
        if (MessageBox.Show(this, "Stop now? You can start this again later; finished downloads are kept.", Text,
            MessageBoxButtons.YesNo, MessageBoxIcon.Question) == DialogResult.Yes && busy) work.Stop();
    }

    void Step(string s)
    {
        if (!busy) return;
        string[] p = s.Split('\t');
        text.Text = p.Length == 3 ? "Step " + p[1] + " of " + p[2] + ": " + p[0] : p[0];
        detail.Text = p[0].StartsWith("Python") ? "This takes a few minutes." : "";
        bar.Style = ProgressBarStyle.Marquee;
        name = "";
    }

    void Progress(string n, double done, double total)
    {
        if (!busy || total <= 0) return;
        if (n != name) { name = n; since = DateTime.Now; sinceDone = done; }
        bar.Style = ProgressBarStyle.Continuous;
        bar.Value = Math.Max(0, Math.Min(100, (int)(100 * done / total)));
        double s = (DateTime.Now - since).TotalSeconds, speed = s > 3 ? (done - sinceDone) / s : 0;
        string rest = speed > 1000 ? ", " + (speed / 1e6).ToString("0.0") + " MB/s, about "
            + Math.Ceiling((total - done) / speed / 60) + " min" : "";
        detail.Text = n + "\n" + (done / 1e9).ToString("0.00") + " of " + (total / 1e9).ToString("0.00") + " GB" + rest
            + (done >= total ? "\nChecking and unpacking" : "");
    }

    [STAThread]
    static void Main(string[] args)
    {
        string mode = args.Length > 0 ? args[0] : "";
        // A program cannot delete the file it runs from, so it continues from a copy.
        if (mode == "--uninstall" && Application.ExecutablePath.StartsWith(Place.Program, StringComparison.OrdinalIgnoreCase))
        {
            string copy = Path.Combine(Path.GetTempPath(), "LocalAIWorkshop-remove.exe");
            File.Copy(Application.ExecutablePath, copy, true);
            Process.Start(new ProcessStartInfo(copy, mode) { UseShellExecute = false, WorkingDirectory = Path.GetTempPath() });
            return;
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        // The window is in English, so its numbers are too.
        System.Globalization.CultureInfo.DefaultThreadCurrentCulture = Thread.CurrentThread.CurrentCulture
            = System.Globalization.CultureInfo.InvariantCulture;
        bool only;
        using (new Mutex(false, "Local\\LocalAIWorkshop-setup-" + Place.Port, out only))
            if (only) Application.Run(new SetupWindow(mode));
            else MessageBox.Show("Setup is already open.", Place.Name);
    }
}
