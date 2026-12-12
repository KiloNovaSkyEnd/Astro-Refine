using Microsoft.Win32;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media.Imaging;

namespace AstroRestore;

public partial class MainWindow : Window
{
    private sealed record Document(string Name, string Path, bool Original);
    private sealed record HistoryStep(Document Result, Document? Auxiliary = null);
    private readonly Engine engine = new();
    private readonly List<HistoryStep> history = new();
    private int historyIndex = -1;
    private readonly string scratch = Path.Combine(Path.GetTempPath(), "AstroRestore-" + Guid.NewGuid().ToString("N"));
    private CancellationTokenSource? job;
    private CancellationTokenSource? drawing;
    private Frame? frame;
    private Document? shown;
    private bool ready;
    private bool fitting = true;
    private double scale = 1;
    private double left, top;
    private Point? drag;

    private const string Filters = "Astronomical images|*.xisf;*.fits;*.fit;*.fts;*.tif;*.tiff|XISF|*.xisf|FITS|*.fits|TIFF|*.tif";

    public MainWindow()
    {
        InitializeComponent();
        ready = true;
        BuildPanel();
        Loaded += async (_, _) =>
        {
            string[] args = Environment.GetCommandLineArgs();
            string? image = null;
            for (int i = 1; i < args.Length; ++i)
            {
                if (args[i] == "--process" && i + 1 < args.Length)
                {
                    Product.SelectedIndex = args[++i] switch { "noise" => 1, "stars" => 2, "graxpert" => GraXpertIndex, _ => 0 };
                }
                else if (File.Exists(args[i])) image = args[i];
            }
            if (image is not null) await OpenImageAsync(image);
        };
    }

    private async Task RunJob(string caption, Func<CancellationToken, Task> action)
    {
        if (job is not null) return;
        using var operation = new CancellationTokenSource();
        job = operation;
        Progress.Visibility = Visibility.Visible;
        Progress.IsIndeterminate = true;
        OpenButton.IsEnabled = SaveButton.IsEnabled = RunButton.IsEnabled = false;
        Documents.IsEnabled = Product.IsEnabled = false;
        CancelButton.IsEnabled = true;
        UpdateHistoryButtons();
        if (fastestButton is not null) fastestButton.IsEnabled = false;
        Status.Text = caption;
        try { await action(operation.Token); }
        catch (OperationCanceledException) { Status.Text = "Operation cancelled."; }
        catch (Exception error) { Status.Text = error.Message; }
        finally
        {
            job = null;
            Progress.Visibility = Visibility.Collapsed;
            OpenButton.IsEnabled = Documents.IsEnabled = Product.IsEnabled = true;
            RunButton.IsEnabled = SaveButton.IsEnabled = shown is not null;
            CancelButton.IsEnabled = false;
            if (fastestButton is not null) fastestButton.IsEnabled = true;
            UpdateHistoryButtons();
        }
    }

    private async void OpenClick(object sender, RoutedEventArgs e)
    {
        if (job is not null) return;
        var picker = new OpenFileDialog { Filter = Filters, CheckFileExists = true };
        if (picker.ShowDialog(this) == true) await OpenImageAsync(picker.FileName);
    }

    private Task OpenImageAsync(string file) => RunJob("Opening " + Path.GetFileName(file) + "…", async cancel =>
    {
        var document = new Document("Original", file, true);
        await LoadPreviewAsync(document, cancel);
        history.Clear();
        history.Add(new HistoryStep(document));
        historyIndex = 0;
        RefreshHistory(document);
    });

    private string ScratchFile(string extension)
    {
        Directory.CreateDirectory(scratch);
        return Path.Combine(scratch, Guid.NewGuid().ToString("N") + extension);
    }

    private async Task LoadPreviewAsync(Document document, CancellationToken cancel)
    {
        string buffer = ScratchFile(".arv");
        Frame loaded;
        try
        {
            await engine.RunAsync(["preview", document.Path, buffer], cancel);
            loaded = await Task.Run(() => Frame.Read(buffer), cancel);
        }
        finally { File.Delete(buffer); }
        cancel.ThrowIfCancellationRequested();
        bool sameGeometry = frame?.Width == loaded.Width && frame.Height == loaded.Height;
        frame = loaded;
        shown = document;
        if (!sameGeometry) fitting = true;
        EmptyCanvas.Visibility = Visibility.Collapsed;
        BayerMode.IsEnabled = loaded.Channels == 1;
        DocumentTitle.Text = document.Original ? Path.GetFileName(document.Path) : document.Name;
        Status.Text = $"{loaded.Width} × {loaded.Height}   {(loaded.Channels == 3 ? "RGB" : "Mono")}"
                    + (loaded.Pattern.Length == 0 ? "" : $"   Bayer {loaded.Pattern} (preview)");
        await RenderPreviewAsync();
    }

    private async Task RenderPreviewAsync(bool debounce = false)
    {
        if (frame is null) return;
        drawing?.Cancel();
        using var render = new CancellationTokenSource();
        drawing = render;
        Frame image = frame;
        string mode = ItemText(StretchMode);
        string bayer = ItemText(BayerMode);
        string pattern = bayer == "Bayer Auto" ? image.Pattern : bayer;
        double brightness = Brightness.Value;
        try
        {
            if (debounce) await Task.Delay(55, render.Token);
            BitmapSource bitmap = await Task.Run(() => Preview.Render(image, mode, pattern, brightness, render.Token), render.Token);
            if (!render.IsCancellationRequested)
            {
                ImageSurface.Source = bitmap;
                if (fitting) Fit(); else PlaceImage();
            }
        }
        catch (OperationCanceledException) { }
        catch (Exception error) { Status.Text = error.Message; }
        finally { if (drawing == render) drawing = null; }
    }

    private static string ItemText(ComboBox box) => ((ComboBoxItem?)box.SelectedItem)?.Content?.ToString() ?? "";

    private async void DisplayChanged(object sender, RoutedEventArgs e)
    {
        if (ready) await RenderPreviewAsync(debounce: true);
    }

    private async void DocumentChanged(object sender, SelectionChangedEventArgs e)
    {
        if (job is not null || Documents.SelectedItem is not Document doc || doc == shown) return;
        int index = history.FindIndex(step => step.Result == doc || step.Auxiliary == doc);
        if (index < 0) return;
        await ShowHistoryAsync(doc, index);
        if (shown != doc) Documents.SelectedItem = shown;
    }

    private void RefreshHistory(Document selected)
    {
        Documents.Items.Clear();
        foreach (HistoryStep step in history)
        {
            Documents.Items.Add(step.Result);
            if (step.Auxiliary is not null) Documents.Items.Add(step.Auxiliary);
        }
        Documents.SelectedItem = selected;
    }

    private void UpdateHistoryButtons()
    {
        UndoButton.IsEnabled = job is null && historyIndex > 0;
        RedoButton.IsEnabled = job is null && historyIndex >= 0 && historyIndex + 1 < history.Count;
    }

    private Task ShowHistoryAsync(Document document, int index) =>
        RunJob("Opening " + document.Name + "…", async cancel =>
        {
            await LoadPreviewAsync(document, cancel);
            historyIndex = index;
            Documents.SelectedItem = document;
        });

    private async void UndoClick(object sender, RoutedEventArgs e)
    {
        if (UndoButton.IsEnabled) await ShowHistoryAsync(history[historyIndex - 1].Result, historyIndex - 1);
    }

    private async void RedoClick(object sender, RoutedEventArgs e)
    {
        if (RedoButton.IsEnabled) await ShowHistoryAsync(history[historyIndex + 1].Result, historyIndex + 1);
    }

    private async void RunClick(object sender, RoutedEventArgs e)
    {
        if (shown is not Document input || frame is null) return;
        if (frame.Channels == 1 && (Preview.IsBayer(frame.Pattern) || Preview.IsBayer(ItemText(BayerMode))))
        {
            Status.Text = "This is a raw Bayer mosaic. Open a debayered RGB image before applying a model.";
            return;
        }
        await RunJob($"Applying {ItemText(Product)}…", async cancel =>
        {
            var timer = System.Diagnostics.Stopwatch.StartNew();
            string output;
            string? auxiliary;
            string auxiliaryName;
            if (Product.SelectedIndex == GraXpertIndex)
            {
                if (!File.Exists(graxpertExe))
                    throw new InvalidOperationException("GraXpert is missing. Open Additional Options and choose GraXpert.exe.");
                string correction = ItemText(Pane.Correction!);
                string smoothing = Pane.Numbers["smoothing"].Argument;
                string model = ItemText(Pane.AiModel!);
                bool useGpu = Checked("gpu"), includeBackground = Checked("background");
                (output, auxiliary) = await ExtractBackgroundAsync(input.Path, correction, smoothing, model,
                    useGpu, includeBackground, cancel);
                auxiliaryName = "GraXpert background";
            }
            else
            {
                string extension = Path.GetExtension(input.Path);
                output = ScratchFile(extension);
                auxiliary = Product.SelectedIndex == 2 && Checked("stars") ? ScratchFile(extension) : null;
                await engine.RunAsync(ProcessArgs(input.Path, output, auxiliary), cancel);
                auxiliaryName = "Stars";
            }
            double seconds = timer.Elapsed.TotalSeconds;
            int next = historyIndex + 1;
            var result = new Document($"{ProcessName} result {next}", output, false);
            await LoadPreviewAsync(result, cancel);
            if (next < history.Count) history.RemoveRange(next, history.Count - next);
            history.Add(new HistoryStep(result, auxiliary is null ? null : new Document($"{auxiliaryName} {next}", auxiliary, false)));
            historyIndex = next;
            RefreshHistory(result);
            Status.Text = $"{ProcessName} completed in {seconds:F2} s. Choose Save As to export.";
        });
    }

    private async Task<(string, string?)> ExtractBackgroundAsync(string input, string correction,
        string smoothing, string model, bool useGpu, bool includeBackground, CancellationToken cancel)
    {
        bool xisf = Path.GetExtension(input).Equals(".xisf", StringComparison.OrdinalIgnoreCase);
        string source = input;
        string? intermediate = null, intermediateBackground = null;
        try
        {
            if (xisf)
            {
                source = ScratchFile(".tif");
                await engine.RunAsync(["convert", input, source], cancel);
            }
            await engine.ReleaseAsync(cancel);
            string outputBase = ScratchFile("");
            if (xisf)
            {
                intermediate = outputBase + ".fits";
                if (includeBackground) intermediateBackground = outputBase + "_background.fits";
            }
            (string output, string? background) = await GraXpert.RunAsync(graxpertExe!, source, outputBase,
                correction, smoothing, model, useGpu, includeBackground, cancel);
            if (!xisf) return (output, background);

            string correctedXisf = ScratchFile(".xisf");
            await engine.RunAsync(["convert", output, correctedXisf, "--xisf-metadata-from", input], cancel);
            if (background is null) return (correctedXisf, null);
            string backgroundXisf = ScratchFile(".xisf");
            await engine.RunAsync(["convert", background, backgroundXisf, "--xisf-metadata-from", input], cancel);
            return (correctedXisf, backgroundXisf);
        }
        finally
        {
            if (xisf && source != input) File.Delete(source);
            if (intermediate is not null) File.Delete(intermediate);
            if (intermediateBackground is not null) File.Delete(intermediateBackground);
        }
    }

    private async void SaveClick(object sender, RoutedEventArgs e)
    {
        if (shown is not Document document || job is not null) return;
        string extension = Path.GetExtension(document.Path);
        var picker = new SaveFileDialog
        {
            Filter = Filters, DefaultExt = extension, AddExtension = true, OverwritePrompt = false,
            FileName = Path.GetFileNameWithoutExtension(document.Original ? document.Path : document.Name) + "_copy" + extension
        };
        if (picker.ShowDialog(this) != true) return;
        await RunJob("Saving " + Path.GetFileName(picker.FileName) + "…", async cancel =>
        {
            string target = picker.FileName;
            string source = document.Path;
            string targetExtension = Path.GetExtension(target);
            if (!extension.Equals(targetExtension, StringComparison.OrdinalIgnoreCase))
            {
                source = ScratchFile(targetExtension);
                await engine.RunAsync(["convert", document.Path, source, "--depth", ItemText(depthBox)], cancel);
            }
            await Task.Run(() => ExportFile(source, target, cancel), cancel);
            Status.Text = "Saved " + picker.FileName;
        });
    }

    private static void ExportFile(string source, string target, CancellationToken cancel)
    {
        string folder = Path.GetDirectoryName(Path.GetFullPath(target))!;
        string staged = Path.Combine(folder, ".astro-" + Guid.NewGuid().ToString("N"));
        try
        {
            File.Copy(source, staged, overwrite: false);
            cancel.ThrowIfCancellationRequested();
            File.Move(staged, target, overwrite: false);
        }
        finally { File.Delete(staged); }
    }

    private void DragImage(object sender, DragEventArgs e)
    {
        e.Effects = job is null && e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None;
        e.Handled = true;
    }

    private async void DropImage(object sender, DragEventArgs e)
    {
        if (job is null && e.Data.GetData(DataFormats.FileDrop) is string[] { Length: 1 } files)
            await OpenImageAsync(files[0]);
    }

    private void PlaceImage()
    {
        if (frame is null) return;
        ImageSurface.Width = frame.Width * scale;
        ImageSurface.Height = frame.Height * scale;
        Canvas.SetLeft(ImageSurface, left);
        Canvas.SetTop(ImageSurface, top);
        ZoomText.Text = $"{scale:P0}";
    }

    private void Fit()
    {
        if (frame is null || Viewport.ActualWidth == 0 || Viewport.ActualHeight == 0) return;
        fitting = true;
        scale = Math.Min(Viewport.ActualWidth / frame.Width, Viewport.ActualHeight / frame.Height);
        scale = Math.Min(1, scale);
        left = (Viewport.ActualWidth - frame.Width * scale) / 2;
        top = (Viewport.ActualHeight - frame.Height * scale) / 2;
        PlaceImage();
    }

    private Point Center() => new(Viewport.ActualWidth / 2, Viewport.ActualHeight / 2);

    private void Zoom(double value, Point anchor)
    {
        if (frame is null) return;
        fitting = false;
        double next = Math.Clamp(value, .01, 16);
        left = anchor.X - (anchor.X - left) * next / scale;
        top = anchor.Y - (anchor.Y - top) * next / scale;
        scale = next;
        PlaceImage();
    }

    private void ZoomWheel(object sender, MouseWheelEventArgs e)
    {
        Zoom(scale * Math.Pow(1.25, e.Delta / 120.0), e.GetPosition(Viewport));
        e.Handled = true;
    }

    private void PanStart(object sender, MouseButtonEventArgs e)
    {
        if (frame is null) return;
        drag = e.GetPosition(Viewport);
        Viewport.CaptureMouse();
        Viewport.Cursor = Cursors.SizeAll;
    }

    private void PanMove(object sender, MouseEventArgs e)
    {
        if (drag is not Point previous) return;
        Point next = e.GetPosition(Viewport);
        left += next.X - previous.X;
        top += next.Y - previous.Y;
        drag = next;
        fitting = false;
        PlaceImage();
    }

    private void PanEnd(object sender, MouseButtonEventArgs e)
    {
        drag = null;
        Viewport.ReleaseMouseCapture();
        Viewport.Cursor = Cursors.Arrow;
    }

    private void ViewportChanged(object sender, SizeChangedEventArgs e) { if (ready && fitting) Fit(); }
    private void FitClick(object sender, RoutedEventArgs e) => Fit();
    private void ActualClick(object sender, RoutedEventArgs e) => Zoom(1, Center());
    private void ZoomInClick(object sender, RoutedEventArgs e) => Zoom(scale * 1.25, Center());
    private void ZoomOutClick(object sender, RoutedEventArgs e) => Zoom(scale / 1.25, Center());
    private void OriginalClick(object sender, RoutedEventArgs e) => StretchMode.SelectedIndex = 2;
    private void NeutralClick(object sender, RoutedEventArgs e) => StretchMode.SelectedIndex = 0;
    private void CancelClick(object sender, RoutedEventArgs e) => job?.Cancel();
    private void ExitClick(object sender, RoutedEventArgs e) => Close();

    protected override void OnPreviewKeyDown(KeyEventArgs e)
    {
        if (Keyboard.Modifiers == ModifierKeys.Control && e.OriginalSource is not System.Windows.Controls.Primitives.TextBoxBase)
        {
            if (e.Key == Key.Z && UndoButton.IsEnabled) { UndoClick(this, e); e.Handled = true; }
            if (e.Key == Key.Y && RedoButton.IsEnabled) { RedoClick(this, e); e.Handled = true; }
        }
        if (Keyboard.Modifiers == ModifierKeys.Control && e.Key == Key.O) OpenClick(this, e);
        if (Keyboard.Modifiers == (ModifierKeys.Control | ModifierKeys.Shift) && e.Key == Key.S) SaveClick(this, e);
        base.OnPreviewKeyDown(e);
    }

    protected override void OnClosing(System.ComponentModel.CancelEventArgs e)
    {
        if (job is not null) { job.Cancel(); e.Cancel = true; return; }
        drawing?.Cancel();
        engine.Dispose();
        try
        {
            var directory = new DirectoryInfo(scratch);
            string parent = Path.GetFullPath(Path.GetTempPath()).TrimEnd(Path.DirectorySeparatorChar);
            if (directory.Exists && directory.Parent?.FullName == parent
                && directory.Name.StartsWith("AstroRestore-", StringComparison.Ordinal)
                && !directory.Attributes.HasFlag(FileAttributes.ReparsePoint))
                directory.Delete(recursive: true);
        }
        catch (IOException) { }
        base.OnClosing(e);
    }
}
