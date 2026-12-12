function writeFloatTiff(path, image)
{
   // The TIFF module clips some floating-point values during export. Write an
   // uncompressed planar TIFF directly from the view's floating-point samples.
   let width = image.width, height = image.height;
   let channels = image.numberOfNominalChannels;
   let bytesPerSample = image.bitsPerSample === 64 ? 8 : 4;
   if (channels != 1 && channels != 3)
      throw new Error("Expected a mono or RGB view.");
   let rows = 64;
   let stripsPerChannel = Math.ceil(height / rows);
   let count = stripsPerChannel * channels;
   let entries = 11;
   let tableEnd = 8 + 2 + entries * 12 + 4;
   let bitsOffset = tableEnd;
   let sampleFormatOffset = bitsOffset + (channels == 3 ? 6 : 0);
   let offsetsOffset = sampleFormatOffset + (channels == 3 ? 6 : 0);
   let lengthsOffset = offsetsOffset + (count > 1 ? count * 4 : 0);
   let dataOffset = lengthsOffset + (count > 1 ? count * 4 : 0);
   if (dataOffset + width * height * channels * bytesPerSample > 0xffffffff)
      throw new Error("This view exceeds the classic TIFF bridge limit.");

   let header = new ArrayBuffer(dataOffset);
   let table = new DataView(header);
   function word(offset, value) { table.setUint16(offset, value, true); }
   function longword(offset, value) { table.setUint32(offset, value, true); }
   word(0, 0x4949);
   word(2, 42);
   longword(4, 8);
   word(8, entries);
   let index = 10;
   function tag(id, type, n, value)
   {
      word(index, id);
      word(index + 2, type);
      longword(index + 4, n);
      longword(index + 8, value);
      index += 12;
   }
   tag(256, 4, 1, width);
   tag(257, 4, 1, height);
   tag(258, 3, channels, channels == 3 ? bitsOffset : 8 * bytesPerSample);
   tag(259, 3, 1, 1);
   tag(262, 3, 1, channels == 3 ? 2 : 1);
   tag(273, 4, count, count > 1 ? offsetsOffset : dataOffset);
   tag(277, 3, 1, channels);
   tag(278, 4, 1, rows);
   tag(279, 4, count, count > 1 ? lengthsOffset : width * height * bytesPerSample);
   tag(284, 3, 1, channels == 3 ? 2 : 1);
   tag(339, 3, channels, channels == 3 ? sampleFormatOffset : 3);
   if (channels == 3)
      for (let c = 0; c < 3; ++c)
      {
         word(bitsOffset + c * 2, 8 * bytesPerSample);
         word(sampleFormatOffset + c * 2, 3);
      }
   let offset = dataOffset;
   for (let strip = 0; count > 1 && strip < count; ++strip)
   {
      let y = (strip % stripsPerChannel) * rows;
      let length = width * Math.min(rows, height - y) * bytesPerSample;
      longword(offsetsOffset + strip * 4, offset);
      longword(lengthsOffset + strip * 4, length);
      offset += length;
   }

   let file = new File;
   file.createForWriting(path);
   try
   {
      file.write(new ByteArray(new Uint8Array(header)));
      for (let c = 0; c < channels; ++c)
         for (let y = 0; y < height; y += rows)
         {
            let bottom = Math.min(y + rows, height);
            let length = width * (bottom - y);
            let samples = bytesPerSample === 8 ? new Float64Array(length) : new Float32Array(length);
            image.getSamples(samples, new Rect(0, y, width, bottom), c);
            file.write(new ByteArray(samples));
         }
   }
   finally { file.close(); }
}

function restoreView(source, exe, operation, options, starOutput)
{
   if (source.isNull || !source.isMainView)
      throw new Error("Select the main view of an image.");
   if (!File.exists(exe))
      throw new Error("Select the AstroRestore Windows executable.");

   let prefix = File.uniqueFileName(File.systemTempDirectory, 16, "astro-restore-", ".tmp");
   let input = prefix + "-input.tif";
   let output = prefix + "-output.tif";
   let layer = prefix + "-stars.tif";
   let windows = [];
   let withStars = operation == "stars" || starOutput;
   let metadata = source.window.keywords;
   let display = source.stf;
   try
   {
      writeFloatTiff(input, source.image);

      let args = [operation, input, output].concat(options);
      if (withStars)
         args = args.concat(["--stars-out", layer]);
      let worker = new ExternalProcess;
      worker.start(exe, args);
      if (!worker.waitForStarted(-1))
         throw new Error("Cannot start AstroRestore.");
      worker.waitForFinished(-1);
      if (worker.exitCode != 0 || !File.exists(output) || (withStars && !File.exists(layer)))
         throw new Error("AstroRestore failed. " + String(worker.stderr));

      let paths = withStars ? [output, layer] : [output];
      for (let i = 0; i < paths.length; ++i)
      {
         let opened = ImageWindow.open(paths[i], source.id + (i ? "_Stars" : "_" + operation),
                                       "no-dialog ignore-out-of-range");
         windows = windows.concat(opened);
         if (opened.length != 1)
            throw new Error("Cannot read an AstroRestore output.");
         opened[0].keywords = metadata;
         if (i == 0)
            opened[0].mainView.stf = display;
      }
      return windows;
   }
   catch (error)
   {
      windows.forEach(function(window) { window.forceClose(); });
      throw error;
   }
   finally
   {
      [input, output, layer].forEach(function(path) { if (File.exists(path)) File.remove(path); });
   }
}
