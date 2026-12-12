using System.Globalization;
using System.Diagnostics;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace AstroRestore;

public partial class MainWindow
{
    private sealed record DeviceChoice(string Label, string Id);
    private sealed class ProcessPane
    {
        public StackPanel Layout { get; } = new();
        public StackPanel More { get; } = new();
        public Dictionary<string, Number> Numbers { get; } = new();
        public Dictionary<string, CheckBox> Flags { get; } = new();
        public ComboBox Device { get; } = new() { Width = 150 };
        public ComboBox Depth { get; } = Combo("32F", "64F", "16U", "8U");
        public ComboBox Compression { get; } = Combo("Same as input", "none", "zlib", "zlib+sh", "lz4", "lz4+sh", "lz4hc", "lz4hc+sh");
        public Button Fastest { get; } = new() { Content = "Find Fastest" };
        public ComboBox? Correction { get; set; }
        public ComboBox? AiModel { get; set; }
    }

    private sealed class Number
    {
        private readonly TextBox box = new() { Width = 49, VerticalContentAlignment = VerticalAlignment.Center };
        private readonly Slider slider;
        private readonly int decimals;
        private readonly double min, max;
        private readonly bool logarithmic;
        private double value;
        public Grid Row { get; } = new() { Margin = new Thickness(0, 2, 0, 2) };
        public double Value
        {
            get => value;
            set
            {
                this.value = Math.Round(Math.Clamp(value, min, max), decimals);
                slider.Value = logarithmic ? Math.Log(1 + this.value) : this.value;
                box.Text = this.value.ToString($"F{decimals}", CultureInfo.InvariantCulture);
            }
        }
        public string Argument => value.ToString($"F{decimals}", CultureInfo.InvariantCulture);

        public Number(string label, double initial, double min, double max, int decimals, bool logarithmic)
        {
            this.min = min;
            this.max = max;
            this.decimals = decimals;
            this.logarithmic = logarithmic;
            slider = new Slider
            {
                Minimum = logarithmic ? Math.Log(1 + min) : min,
                Maximum = logarithmic ? Math.Log(1 + max) : max,
                IsSnapToTickEnabled = decimals == 0, TickFrequency = 1,
                VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(5, 0, 2, 0)
            };
            Row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(135) });
            Row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Row.ColumnDefinitions.Add(new ColumnDefinition());
            Row.Children.Add(new TextBlock
            {
                Text = label + ":", TextAlignment = TextAlignment.Right,
                Margin = new Thickness(0, 0, 7, 0), VerticalAlignment = VerticalAlignment.Center
            });
            Grid.SetColumn(box, 1);
            Row.Children.Add(box);
            Grid.SetColumn(slider, 2);
            Row.Children.Add(slider);
            Value = initial;
            slider.ValueChanged += (_, _) =>
            {
                value = Math.Round(logarithmic ? Math.Exp(slider.Value) - 1 : slider.Value, decimals);
                box.Text = Argument;
            };
            box.LostKeyboardFocus += (_, _) => Commit();
            box.KeyDown += (_, e) => { if (e.Key == System.Windows.Input.Key.Enter) Commit(); };
        }

        private void Commit()
        {
            Value = double.TryParse(box.Text, NumberStyles.Float, CultureInfo.InvariantCulture, out double entered)
                && double.IsFinite(entered) ? entered : Value;
        }
    }

    private static readonly string[] ProcessIds = ["detail", "denoise", "stars"];
    private static readonly string[] ProcessLabels = ["Detail Restoration", "Noise Reduction", "Star Separation", "GraXpert AI"];
    private const int GraXpertIndex = 3;
    private string? graxpertExe;
    private readonly Dictionary<int, ProcessPane> panes = new();
    private ProcessPane Pane => panes[Product.SelectedIndex];
    private string ProcessName => ProcessLabels[Product.SelectedIndex];
    private Button? fastestButton => ready && Product.SelectedIndex != GraXpertIndex
        && panes.TryGetValue(Product.SelectedIndex, out var pane) ? pane.Fastest : null;
    private ComboBox depthBox => Pane.Depth;

    private static ComboBox Combo(params string[] values)
    {
        var box = new ComboBox();
        foreach (string item in values) box.Items.Add(new ComboBoxItem { Content = item });
        box.SelectedIndex = 0;
        return box;
    }

    private static void Row(StackPanel panel, string caption, params UIElement[] items)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal };
        if (caption.Length > 0)
            row.Children.Add(new TextBlock
            {
                Text = caption + ":", Width = 129, Margin = new Thickness(0, 0, 6, 0),
                TextAlignment = TextAlignment.Right, VerticalAlignment = VerticalAlignment.Center
            });
        foreach (var item in items) row.Children.Add(item);
        panel.Children.Add(row);
    }

    private static void Heading(StackPanel panel, string label) => panel.Children.Add(new TextBlock
    {
        Text = label, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 12, 0, 3)
    });

    private static Number Numeric(ProcessPane pane, StackPanel layout, string key, string label,
                                  double value, double low, double high, int decimals = 2, bool log = false)
    {
        var control = new Number(label, value, low, high, decimals, log);
        pane.Numbers.Add(key, control);
        layout.Children.Add(control.Row);
        return control;
    }

    private static CheckBox Flag(ProcessPane pane, string id, string label, bool value = false)
    {
        var control = new CheckBox { Content = label, IsChecked = value, Margin = new Thickness(0, 3, 10, 3) };
        pane.Flags.Add(id, control);
        return control;
    }

    private void BuildPanel()
    {
        ProcessPanel.Children.Clear();
        Advanced.Children.Clear();
        int index = Product.SelectedIndex;
        if (!panes.TryGetValue(index, out var pane))
        {
            pane = new ProcessPane();
            panes.Add(index, pane);
            if (index == GraXpertIndex)
                BackgroundExtraction(pane);
            else
            {
                Row(pane.Layout, "ML Version", Combo(new[] { "Latest (ML 5)", "Latest (ML 3.1)", "ML 11" }[index]));
                if (index == 0) Detail(pane);
                else if (index == 1) Noise(pane);
                else Stars(pane);
                Numeric(pane, pane.More, "overlap", "Tile Overlap", .20, 0, .50);
                pane.Device.DisplayMemberPath = "Label";
                SetDevices(pane, [
                    new("Automatic", "auto"), new("DirectML 0", "dml0"), new("DirectML 1", "dml1"), new("CPU", "cpu")
                ], "auto");
                pane.Fastest.Click += async (_, _) => await BenchmarkAsync(pane, index);
                Row(pane.More, "Compute Device", pane.Device, pane.Fastest);
                Row(pane.More, "XISF Compression", pane.Compression);
            }
            Row(pane.More, "Output Depth", pane.Depth);
        }
        ProcessPanel.Children.Add(pane.Layout);
        Advanced.Children.Add(pane.More);
    }

    private void BackgroundExtraction(ProcessPane pane)
    {
        graxpertExe ??= GraXpert.FindExecutable();
        Heading(pane.Layout, "AI Background Extraction");
        pane.AiModel = Combo([.. GraXpert.InstalledModels(), "Automatic"]);
        pane.Correction = Combo("Subtraction", "Division");
        Row(pane.Layout, "AI Model", pane.AiModel);
        Row(pane.Layout, "Correction", pane.Correction);
        Numeric(pane, pane.Layout, "smoothing", "Smoothing", 0, 0, 1);
        Row(pane.Layout, "", Flag(pane, "background", "Generate Background Image", true));
        Row(pane.Layout, "", Flag(pane, "gpu", "Use GPU", true));
        var executable = new TextBlock { Width = 215, TextTrimming = TextTrimming.CharacterEllipsis,
                                         VerticalAlignment = VerticalAlignment.Center };
        void Refresh()
        {
            executable.Text = File.Exists(graxpertExe)
                ? "GraXpert " + FileVersionInfo.GetVersionInfo(graxpertExe!).FileVersion
                : "Choose GraXpert executable…";
            executable.ToolTip = graxpertExe;
        }
        Refresh();
        var browse = new Button { Content = "Browse…" };
        browse.Click += (_, _) =>
        {
            var picker = new Microsoft.Win32.OpenFileDialog { Filter = "GraXpert executable|*.exe", CheckFileExists = true };
            if (picker.ShowDialog(this) != true) return;
            graxpertExe = picker.FileName;
            Refresh();
            try { GraXpert.SaveExecutable(picker.FileName); }
            catch (IOException error) { Status.Text = error.Message; }
            catch (UnauthorizedAccessException error) { Status.Text = error.Message; }
        };
        Row(pane.More, "", executable, browse);
    }

    private static void Detail(ProcessPane pane)
    {
        Heading(pane.Layout, "Stellar Adjustments");
        var stars = Numeric(pane, pane.Layout, "sharpen-stars", "Sharpen Stars", .50, 0, .70);
        var halos = Numeric(pane, pane.Layout, "adjust-halos", "Adjust Star Halos", .26, -.50, .50);
        Heading(pane.Layout, "Nonstellar Adjustments");
        var automatic = Flag(pane, "auto", "Automatic PSF", true);
        Row(pane.Layout, "", automatic);
        var psf = Numeric(pane, pane.Layout, "psf-diameter", "PSF Diameter (pixels)", 0, 0, 8, 1);
        var sharp = Numeric(pane, pane.Layout, "sharpen-nonstellar", "Sharpen Nonstellar", .50, 0, 1);
        Heading(pane.Layout, "Options");
        var correct = Flag(pane, "correct-only", "Correct Only");
        var lunar = Flag(pane, "lunar-planetary", "Lunar/Planetary Mode");
        Row(pane.Layout, "", correct, lunar);
        (double Stars, double Halos, double PSF, double Sharp, bool Auto, bool Correct)? saved = null;
        bool updating = false;
        void Update()
        {
            if (updating) return;
            updating = true;
            bool only = correct.IsChecked == true;
            bool planet = lunar.IsChecked == true;
            if ((only || planet) && saved is null)
                saved = (stars.Value, halos.Value, psf.Value, sharp.Value, automatic.IsChecked == true, only);
            if (!only && !planet && saved is { } previous)
            {
                stars.Value = previous.Stars;
                halos.Value = previous.Halos;
                automatic.IsChecked = previous.Auto;
                if (previous.Correct)
                {
                    psf.Value = previous.PSF;
                    sharp.Value = previous.Sharp;
                }
                saved = null;
            }
            if (only || planet)
            {
                automatic.IsChecked = only;
                stars.Value = halos.Value = 0;
            }
            if (only) sharp.Value = 0;
            if (automatic.IsChecked == true) psf.Value = 0;
            psf.Row.IsEnabled = automatic.IsChecked != true && !only;
            stars.Row.IsEnabled = halos.Row.IsEnabled = automatic.IsEnabled = !only && !planet;
            correct.IsEnabled = !planet;
            lunar.IsEnabled = sharp.Row.IsEnabled = !only;
            updating = false;
        }
        foreach (var check in new[] { correct, lunar, automatic })
        {
            check.Checked += (_, _) => Update();
            check.Unchecked += (_, _) => Update();
        }
        Update();
    }

    private static void Noise(ProcessPane pane)
    {
        Heading(pane.Layout, "Options");
        var color = Flag(pane, "color", "Intensity/Color Separation");
        var frequency = Flag(pane, "frequency", "Frequency Separation");
        Row(pane.Layout, "", color, frequency);
        Heading(pane.Layout, "Denoise");
        var modes = new[]
        {
            new[] { Numeric(pane, pane.Layout, "strength", "Denoise", 1, 0, 1) },
            new[] { Numeric(pane, pane.Layout, "intensity", "Denoise Intensity", .70, 0, 1),
                    Numeric(pane, pane.Layout, "chroma", "Denoise Color", .80, 0, 1) },
            new[] { Numeric(pane, pane.Layout, "high", "Denoise HF", .90, 0, 1),
                    Numeric(pane, pane.Layout, "low", "Denoise LF", .90, 0, 1) },
            new[] { Numeric(pane, pane.Layout, "high-i", "Denoise HF Intensity", .61, 0, 1),
                    Numeric(pane, pane.Layout, "high-c", "Denoise HF Color", .81, 0, 1),
                    Numeric(pane, pane.Layout, "low-i", "Denoise LF Intensity", .26, 0, 1),
                    Numeric(pane, pane.Layout, "low-c", "Denoise LF Color", .59, 0, 1) }
        };
        var scale = Numeric(pane, pane.Layout, "frequency-scale", "HF/LF Scale (pixels)", 5, 1, 100, 1, true);
        Numeric(pane, pane.Layout, "iterations", "Iterations", 2, 1, 5, 0);
        void Update()
        {
            int mode = (color.IsChecked == true ? 1 : 0) + (frequency.IsChecked == true ? 2 : 0);
            for (int i = 0; i < modes.Length; ++i)
                foreach (var control in modes[i]) control.Row.Visibility = i == mode ? Visibility.Visible : Visibility.Collapsed;
            scale.Row.Visibility = mode >= 2 ? Visibility.Visible : Visibility.Collapsed;
        }
        color.Checked += (_, _) => Update();
        color.Unchecked += (_, _) => Update();
        frequency.Checked += (_, _) => Update();
        frequency.Unchecked += (_, _) => Update();
        Update();
    }

    private static void Stars(ProcessPane pane)
    {
        Heading(pane.Layout, "Options");
        var stars = Flag(pane, "stars", "Generate Star Image", true);
        var screen = Flag(pane, "screen", "Unscreen Stars");
        Row(pane.Layout, "", stars, screen);
        stars.Checked += (_, _) => screen.IsEnabled = true;
        stars.Unchecked += (_, _) => { screen.IsChecked = false; screen.IsEnabled = false; };
    }

    private static void SetDevices(ProcessPane pane, IEnumerable<DeviceChoice> devices, string selected)
    {
        pane.Device.Items.Clear();
        foreach (var device in devices)
        {
            pane.Device.Items.Add(device);
            if (device.Id == selected) pane.Device.SelectedItem = device;
        }
        if (pane.Device.SelectedItem is null) pane.Device.SelectedIndex = 0;
    }

    private Task BenchmarkAsync(ProcessPane pane, int index) => RunJob("Finding the fastest compute device…", async cancel =>
    {
        using var report = await engine.FindFastestAsync(ProcessIds[index], cancel);
        var fastest = report.RootElement.GetProperty("fastest");
        string name = fastest.GetProperty("name").GetString()!;
        string id = fastest.GetProperty("device").GetString()!;
        List<DeviceChoice> devices = [new("Automatic (" + name + ")", "auto")];
        foreach (var item in report.RootElement.GetProperty("devices").EnumerateArray())
            devices.Add(new(item.GetProperty("name").GetString()!, item.GetProperty("device").GetString()!));
        SetDevices(pane, devices, id);
        Status.Text = $"Fastest: {name} ({fastest.GetProperty("msPerTile").GetDouble():F1} ms/tile).";
    });

    private bool Checked(string key) => Pane.Flags[key].IsChecked == true;

    private List<string> ProcessArgs(string input, string output, string? stars)
    {
        int index = Product.SelectedIndex;
        string Value(string key) => Pane.Numbers[key].Argument;
        var device = (DeviceChoice)Pane.Device.SelectedItem;
        List<string> args = [ProcessIds[index], input, output, "--device", device.Id,
                             "--depth", ItemText(Pane.Depth), "--overlap", Value("overlap")];
        if (ItemText(Pane.Compression) != "Same as input")
            args.AddRange(["--xisf-compression", ItemText(Pane.Compression)]);
        if (index == 0)
        {
            foreach (string key in new[] { "sharpen-stars", "adjust-halos", "sharpen-nonstellar" })
                args.AddRange(["--" + key, Value(key)]);
            if (!Checked("auto")) args.AddRange(["--psf-diameter", Value("psf-diameter")]);
            if (Checked("correct-only")) args.Add("--correct-only");
            if (Checked("lunar-planetary")) args.Add("--lunar-planetary");
        }
        else if (index == 1)
        {
            args.AddRange(["--iterations", Value("iterations")]);
            if (!Checked("color") && !Checked("frequency")) args.AddRange(["--strength", Value("strength")]);
            else
            {
                args.AddRange(["--frequency-scale", Value("frequency-scale"), "--band-strengths"]);
                string[] keys = (Checked("color"), Checked("frequency")) switch
                {
                    (true, true) => ["high-i", "low-i", "high-c", "low-c"],
                    (true, false) => ["intensity", "intensity", "chroma", "chroma"],
                    _ => ["high", "low", "high", "low"]
                };
                args.AddRange(keys.Select(Value));
            }
        }
        else if (stars is not null)
            args.AddRange(["--stars-out", stars, "--stars-mode", Checked("screen") ? "screen" : "add"]);
        return args;
    }

    private void ProductChanged(object sender, SelectionChangedEventArgs e) { if (ready) BuildPanel(); }
    private void ResetClick(object sender, RoutedEventArgs e)
    {
        if (job is not null) return;
        panes.Remove(Product.SelectedIndex);
        BuildPanel();
    }
}
