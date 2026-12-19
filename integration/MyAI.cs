using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;

[assembly: AssemblyTitle("Tokosaki")]
[assembly: AssemblyProduct("Tokosaki")]
[assembly: AssemblyDescription("Tokosaki")]

internal static class Tokosaki
{
    private static int Main()
    {
        string root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        string python = Path.Combine(root, @".venv\Scripts\pythonw.exe");
        if (!File.Exists(python) || !File.Exists(Path.Combine(root, "local.py")))
            return 1;
        using (Process child = Process.Start(new ProcessStartInfo(python, "local.py --quiet")
        {
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true
        }))
        {
            return child == null ? 1 : 0;
        }
    }
}
