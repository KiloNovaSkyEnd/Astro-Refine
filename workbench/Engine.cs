using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;

namespace AstroRestore;

internal sealed class Engine : IDisposable
{
    private Process? worker;
    private bool modelResident;
    private readonly SemaphoreSlim gate = new(1);
    private readonly StringBuilder log = new();
    private readonly string executable = Environment.GetEnvironmentVariable("ASTRORESTORE_ENGINE")
        ?? Path.Combine(AppContext.BaseDirectory, "AstroRestoreModels.exe");

    private ProcessStartInfo StartInfo() => new(executable)
    {
        UseShellExecute = false,
        CreateNoWindow = true,
        RedirectStandardInput = true,
        RedirectStandardOutput = true,
        RedirectStandardError = true,
        StandardInputEncoding = new UTF8Encoding(false),
        StandardOutputEncoding = new UTF8Encoding(false),
        StandardErrorEncoding = new UTF8Encoding(false)
    };

    private Process StartWorker()
    {
        if (!File.Exists(executable))
            throw new FileNotFoundException("AstroRestoreModels.exe is required beside the workbench.", executable);
        var start = StartInfo();
        start.ArgumentList.Add("serve");
        var process = Process.Start(start) ?? throw new IOException("Could not start the image engine.");
        process.ErrorDataReceived += (_, message) =>
        {
            if (message.Data is null) return;
            lock (log)
            {
                if (log.Length > 4096) log.Clear();
                log.AppendLine(message.Data);
            }
        };
        process.BeginErrorReadLine();
        return process;
    }

    public async Task RunAsync(IReadOnlyList<string> args, CancellationToken cancel = default)
    {
        await gate.WaitAsync(cancel);
        try
        {
            if (worker is null || worker.HasExited)
            {
                worker?.Dispose();
                worker = StartWorker();
                modelResident = false;
            }
            lock (log) log.Clear();
            try
            {
                await worker.StandardInput.WriteLineAsync(JsonSerializer.Serialize(args).AsMemory(), cancel);
                await worker.StandardInput.FlushAsync(cancel);
                if (args[0] is "detail" or "denoise" or "stars") modelResident = true;
                string? line = await worker.StandardOutput.ReadLineAsync(cancel);
                if (line is null)
                {
                    string details;
                    lock (log) details = log.ToString().Trim();
                    throw new IOException(details.Length == 0 ? "The engine closed unexpectedly." : details);
                }
                using var reply = JsonDocument.Parse(line);
                if (!reply.RootElement.GetProperty("ok").GetBoolean())
                    throw new InvalidOperationException(reply.RootElement.GetProperty("error").GetString());
            }
            catch (Exception error) when (error is OperationCanceledException or IOException or JsonException)
            {
                StopWorker();
                throw;
            }
        }
        finally { gate.Release(); }
    }

    public async Task<JsonDocument> FindFastestAsync(string product, CancellationToken cancel)
    {
        await gate.WaitAsync(cancel);
        try
        {
            StopWorker();
            var start = StartInfo();
            start.ArgumentList.Add("benchmark");
            start.ArgumentList.Add(product);
            using var job = Process.Start(start) ?? throw new IOException("Could not start Find Fastest.");
            job.StandardInput.Close();
            try
            {
                var output = job.StandardOutput.ReadToEndAsync(cancel);
                var error = job.StandardError.ReadToEndAsync(cancel);
                await job.WaitForExitAsync(cancel);
                if (job.ExitCode != 0) throw new IOException(await error);
                return JsonDocument.Parse(await output);
            }
            catch (OperationCanceledException)
            {
                if (!job.HasExited) job.Kill(entireProcessTree: true);
                await job.WaitForExitAsync();
                throw;
            }
        }
        finally { gate.Release(); }
    }

    public async Task ReleaseAsync(CancellationToken cancel)
    {
        await gate.WaitAsync(cancel);
        try { if (modelResident) StopWorker(); }
        finally { gate.Release(); }
    }

    private void StopWorker()
    {
        if (worker is null) return;
        if (!worker.HasExited)
        {
            worker.Kill(entireProcessTree: true);
            worker.WaitForExit();
        }
        worker.Dispose();
        worker = null;
        modelResident = false;
    }

    public void Dispose() => StopWorker();
}
