// Shared by the desktop window (App.cs) and the setup program (Setup.cs).
// Written for the compiler that is part of Windows (C# 5), so building needs no extra tools.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

static class Place
{
    static readonly string Other = Environment.GetEnvironmentVariable("WORKSHOP_HOME"); // tests only
    public static readonly bool Testing = !string.IsNullOrEmpty(Other);
    public static readonly string Name = Testing ? "Local AI Workshop (test)" : "Local AI Workshop";
    public static readonly string Home = Testing ? Other : Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LocalAIWorkshop");
    public static readonly string Program = Path.Combine(Home, "program");
    public static readonly string App = Path.Combine(Program, "Local AI Workshop.exe");
    public static readonly string Setup = Path.Combine(Program, "Setup.exe");
    public static readonly string Port = Environment.GetEnvironmentVariable("WORKSHOP_PORT") ?? "8765";
    public static readonly string RunningName = "Local\\LocalAIWorkshop-" + Port;

    public static string Log(string name)
    {
        string folder = Path.Combine(Home, "logs");
        Directory.CreateDirectory(folder);
        return Path.Combine(folder, name);
    }

    /// True once the desktop window is closed. It holds this name while it runs.
    public static bool WindowClosed(int milliseconds)
    {
        var end = DateTime.Now.AddMilliseconds(milliseconds);
        do
        {
            Mutex other;
            if (!Mutex.TryOpenExisting(RunningName, out other)) return true;
            other.Dispose();
            Thread.Sleep(200);
        } while (DateTime.Now < end);
        return false;
    }
}

/// Everything started in here ends with this program, however it ends.
class Group : IDisposable
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr a, string name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job, int type, byte[] info, int size);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")] static extern bool TerminateJobObject(IntPtr job, uint code);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    IntPtr job = CreateJobObject(IntPtr.Zero, null);

    public Group()
    {
        var info = new byte[144];                       // JOBOBJECT_EXTENDED_LIMIT_INFORMATION, 64 bit
        BitConverter.GetBytes(0x2000).CopyTo(info, 16); // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        SetInformationJobObject(job, 9, info, info.Length);
    }
    public void Add(Process p) { AssignProcessToJobObject(job, p.Handle); }
    public void End() { TerminateJobObject(job, 1); }
    public void Dispose() { if (job != IntPtr.Zero) CloseHandle(job); job = IntPtr.Zero; }
}

static class Look
{
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr w, int what, ref int value, int size);

    public static readonly bool Dark = IsDark();
    public static readonly Color Page = Dark ? Hex(0x14191c) : Hex(0xfbfcfc);
    public static readonly Color Side = Dark ? Hex(0x1a2125) : Hex(0xeef2f2);
    public static readonly Color Text = Dark ? Hex(0xe4eaeb) : Hex(0x1b2529);
    public static readonly Color Quiet = Dark ? Hex(0x9dadb2) : Hex(0x56656a);
    public static readonly Color Line = Dark ? Hex(0x334047) : Hex(0xd5dddd);
    public static readonly Color Action = Dark ? Hex(0x8ed0dc) : Hex(0x17525e);
    public static readonly Color OnAction = Dark ? Hex(0x10242a) : Color.White;
    public static readonly Color Bad = Dark ? Hex(0xff9d91) : Hex(0xa3281e);

    static Color Hex(int rgb) { return Color.FromArgb(255, Color.FromArgb(rgb)); }

    static bool IsDark()
    {
        object v = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            "AppsUseLightTheme", 1);
        return v is int && (int)v == 0;
    }
    [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)] static extern int SetWindowTheme(IntPtr w, string name, string ids);
    public static void ScrollBars(Control c) { if (Dark) SetWindowTheme(c.Handle, "DarkMode_Explorer", null); }

    public static void TitleBar(Form f)
    {
        int on = Dark ? 1 : 0;
        DwmSetWindowAttribute(f.Handle, 20, ref on, 4);
    }
    public static Icon Icon()
    {
        try { return System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
        catch (Exception) { return SystemIcons.Application; }
    }
}
