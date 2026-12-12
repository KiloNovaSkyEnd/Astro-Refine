using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

namespace AstroRestore;

internal static class GraXpert
{
    private static string SettingsPath => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "AstroRestore", "graxpert-path.txt");

    public static string? FindExecutable()
    {
        string? configured = Environment.GetEnvironmentVariable("ASTRORESTORE_GRAXPERT");
        if (File.Exists(configured)) return configured;
        try
        {
            if (File.Exists(SettingsPath))
            {
                configured = File.ReadAllText(SettingsPath).Trim();
                if (File.Exists(configured)) return configured;
            }
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }

        var candidates = new List<string>
        {
            Path.Combine(AppContext.BaseDirectory, "GraXpert", "GraXpert.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "GraXpert", "GraXpert.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "GraXpert", "GraXpert.exe")
        };
        foreach (string path in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator))
            if (!string.IsNullOrWhiteSpace(path))
                candidates.Add(Path.Combine(path.Trim().Trim('"'), "GraXpert.exe"));
        foreach (var folder in new[] { Environment.SpecialFolder.Programs, Environment.SpecialFolder.CommonPrograms })
            candidates.AddRange(ShortcutTargets(Environment.GetFolderPath(folder)));
        return candidates.Where(File.Exists).Distinct(StringComparer.OrdinalIgnoreCase)
            .OrderByDescending(path => FileVersionInfo.GetVersionInfo(path).FileMajorPart)
            .ThenByDescending(path => FileVersionInfo.GetVersionInfo(path).FileMinorPart)
            .ThenByDescending(path => FileVersionInfo.GetVersionInfo(path).FileBuildPart)
            .FirstOrDefault();
    }

    private static List<string> ShortcutTargets(string directory)
    {
        var targets = new List<string>();
        if (!Directory.Exists(directory)) return targets;
        var type = Type.GetTypeFromProgID("WScript.Shell");
        if (type is null) return targets;
        object? shell = null;
        try
        {
            shell = Activator.CreateInstance(type);
            if (shell is null) return targets;
            var options = new EnumerationOptions { RecurseSubdirectories = true, IgnoreInaccessible = true, MaxRecursionDepth = 4 };
            foreach (string path in Directory.EnumerateFiles(directory, "*GraXpert*.lnk", options))
            {
                object? link = null;
                try
                {
                    link = ((dynamic)shell).CreateShortcut(path);
                    if (link is null) continue;
                    string target = ((dynamic)link).TargetPath;
                    if (Path.GetFileNameWithoutExtension(target).StartsWith("GraXpert", StringComparison.OrdinalIgnoreCase))
                        targets.Add(target);
                }
                catch (COMException) { }
                finally { if (link is not null) Marshal.FinalReleaseComObject(link); }
            }
        }
        catch (COMException) { }
        catch (IOException) { }
        finally { if (shell is not null) Marshal.FinalReleaseComObject(shell); }
        return targets;
    }

    public static void SaveExecutable(string path)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(SettingsPath)!);
        File.WriteAllText(SettingsPath, path);
    }

    public static string[] InstalledModels()
    {
        string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "GraXpert", "GraXpert", "bge-ai-models");
        if (!Directory.Exists(folder)) return [];
        return Directory.GetDirectories(folder).Where(path => File.Exists(Path.Combine(path, "model.onnx")))
            .Select(Path.GetFileName).OfType<string>().Where(name => Version.TryParse(name, out _))
            .OrderByDescending(Version.Parse).ToArray();
    }

    public static async Task<(string Result, string? Background)> RunAsync(
        string executable, string input, string outputBase, string correction, string smoothing,
        string model, bool useGpu, bool includeBackground, CancellationToken cancel)
    {
        string extension = Path.GetExtension(input).Equals(".xisf", StringComparison.OrdinalIgnoreCase)
            ? ".xisf" : ".fits";
        string output = outputBase + extension;
        string? background = includeBackground ? outputBase + "_background" + extension : null;
        var start = new ProcessStartInfo(executable)
        {
            WorkingDirectory = Path.GetDirectoryName(executable)!,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true
        };
        List<string> args = [input, "-cli", "-cmd", "background-extraction", "-correction", correction,
                             "-smoothing", smoothing, "-gpu", useGpu ? "true" : "false", "-output", outputBase];
        if (model != "Automatic") args.AddRange(["-ai_version", model]);
        if (includeBackground) args.Add("-bg");
        foreach (string arg in args) start.ArgumentList.Add(arg);
        using var process = Process.Start(start) ?? throw new IOException("Could not start GraXpert.");
        var stdout = process.StandardOutput.ReadToEndAsync(cancel);
        var stderr = process.StandardError.ReadToEndAsync(cancel);
        try { await process.WaitForExitAsync(cancel); }
        catch (OperationCanceledException)
        {
            if (!process.HasExited) process.Kill(entireProcessTree: true);
            await process.WaitForExitAsync();
            throw;
        }
        string details = (await stderr).Trim();
        string summary = (await stdout).Trim();
        if (process.ExitCode != 0 || !File.Exists(output) || (background is not null && !File.Exists(background)))
        {
            if (details.Length == 0) details = summary;
            if (details.Length > 600) details = details[^600..];
            throw new IOException($"GraXpert did not create all requested images (exit {process.ExitCode}). {details}".Trim());
        }
        return (output, background);
    }
}
