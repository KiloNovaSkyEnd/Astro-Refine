using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace AstroRestore;

internal sealed record Frame(int Width, int Height, int Channels, string Pattern, float[] Samples)
{
    public static Frame Read(string path)
    {
        using var stream = File.OpenRead(path);
        var header = new List<byte>();
        while (header.Count < 120)
        {
            int value = stream.ReadByte();
            if (value == 10) break;
            if (value < 0) throw new EndOfStreamException();
            header.Add((byte)value);
        }
        string[] fields = Encoding.ASCII.GetString(header.ToArray()).Split(' ');
        if (fields.Length != 5 || fields[0] != "ARV1"
            || !int.TryParse(fields[1], out int width) || !int.TryParse(fields[2], out int height)
            || !int.TryParse(fields[3], out int channels) || width < 1 || height < 1 || channels is not (1 or 3))
            throw new InvalidDataException("Unsupported preview data.");
        int samples = checked(width * height * channels);
        if (stream.Length - stream.Position != 4L * samples)
            throw new InvalidDataException("Incomplete preview samples.");
        var pixels = new float[samples];
        stream.ReadExactly(MemoryMarshal.AsBytes(pixels.AsSpan()));
        return new Frame(width, height, channels, fields[4] == "-" ? "" : fields[4], pixels);
    }
}

internal static class Preview
{
    public static bool IsBayer(string pattern) => pattern is "RGGB" or "BGGR" or "GBRG" or "GRBG";

    public static BitmapSource Render(Frame frame, string mode, string pattern, double target, CancellationToken cancel)
    {
        pattern = frame.Channels == 1 && IsBayer(pattern) ? pattern : "";
        var stretch = mode == "Original" ? null : Measure(frame, pattern, mode == "Neutral STF", target);
        int stride = checked(frame.Width * 4);
        var pixels = new byte[checked(stride * frame.Height)];
        Parallel.For(0, frame.Height, new ParallelOptions { CancellationToken = cancel }, y =>
        {
            for (int x = 0; x < frame.Width; ++x)
            {
                ReadRgb(frame, pattern, x, y, out float r, out float g, out float b);
                if (stretch is not null)
                {
                    r = Math.Max(0, r - stretch.BlackR);
                    g = Math.Max(0, g - stretch.BlackG);
                    b = Math.Max(0, b - stretch.BlackB);
                    float light = (r + g + b) / 3;
                    if (light > 0)
                    {
                        float scale = Mtf(stretch.Mid, Math.Min(1, light * stretch.Range)) / light;
                        scale = Math.Min(scale, 1 / Math.Max(r, Math.Max(g, b)));
                        r *= scale;
                        g *= scale;
                        b *= scale;
                    }
                }
                int offset = y * stride + x * 4;
                pixels[offset] = ToByte(b);
                pixels[offset + 1] = ToByte(g);
                pixels[offset + 2] = ToByte(r);
                pixels[offset + 3] = 255;
            }
        });
        var bitmap = BitmapSource.Create(frame.Width, frame.Height, 96, 96, PixelFormats.Bgra32, null, pixels, stride);
        bitmap.Freeze();
        return bitmap;
    }

    private sealed record Stretch(float BlackR, float BlackG, float BlackB, float Range, float Mid);

    private static Stretch Measure(Frame frame, string pattern, bool neutral, double target)
    {
        int step = Math.Max(1, (int)Math.Sqrt(frame.Width * (double)frame.Height / 40000));
        if (step % 2 == 0) ++step;
        var red = new List<float>();
        var green = new List<float>();
        var blue = new List<float>();
        var light = new List<float>();
        for (int y = 0; y < frame.Height; y += step)
        for (int x = 0; x < frame.Width; x += step)
        {
            ReadRgb(frame, pattern, x, y, out float r, out float g, out float b);
            red.Add(r);
            green.Add(g);
            blue.Add(b);
            light.Add((r + g + b) / 3);
        }
        float median = Median(light);
        float deviation = Median(light.Select(value => Math.Abs(value - median)).ToList());
        // A flat image still needs a positive distance from the black point.
        float black = median - Math.Max(1e-5f, 2.8f * 1.4826f * deviation);
        float range = 1 / Math.Max(1e-5f, 1 - black);
        float mid = Math.Clamp(Mtf((float)target, Math.Clamp((median - black) * range, 1e-5f, .99999f)), 1e-5f, .99999f);
        return neutral ? new Stretch(black + Median(red) - median, black + Median(green) - median,
                                     black + Median(blue) - median, range, mid)
                       : new Stretch(black, black, black, range, mid);
    }

    private static float Median(List<float> values)
    {
        values.Sort();
        int middle = values.Count / 2;
        return values.Count % 2 == 0 ? (values[middle - 1] + values[middle]) * .5f : values[middle];
    }

    private static float Mtf(float m, float x) => (m - 1) * x / ((2 * m - 1) * x - m);
    private static byte ToByte(float x) => (byte)Math.Clamp((int)(Math.Clamp(x, 0, 1) * 255 + .5f), 0, 255);

    private static void ReadRgb(Frame frame, string pattern, int x, int y, out float r, out float g, out float b)
    {
        int offset = (y * frame.Width + x) * frame.Channels;
        r = frame.Samples[offset];
        if (frame.Channels == 3)
        {
            g = frame.Samples[offset + 1];
            b = frame.Samples[offset + 2];
            return;
        }
        if (pattern.Length == 0)
        {
            g = b = r;
            return;
        }
        r = Debayer(frame, pattern, 'R', x, y);
        g = Debayer(frame, pattern, 'G', x, y);
        b = Debayer(frame, pattern, 'B', x, y);
    }

    private static float Debayer(Frame frame, string pattern, char channel, int x, int y)
    {
        if (pattern[(y & 1) * 2 + (x & 1)] == channel)
            return frame.Samples[y * frame.Width + x];
        float total = 0;
        int count = 0;
        for (int yy = Math.Max(0, y - 1); yy <= Math.Min(frame.Height - 1, y + 1); ++yy)
        for (int xx = Math.Max(0, x - 1); xx <= Math.Min(frame.Width - 1, x + 1); ++xx)
            if (pattern[(yy & 1) * 2 + (xx & 1)] == channel)
            {
                total += frame.Samples[yy * frame.Width + xx];
                ++count;
            }
        return count == 0 ? frame.Samples[y * frame.Width + x] : total / count;
    }
}
