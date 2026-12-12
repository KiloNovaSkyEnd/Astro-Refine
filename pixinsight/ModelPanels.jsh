#include <pjsr/DataType.jsh>
#include <pjsr/Sizer.jsh>
#include <pjsr/NumericControl.jsh>
#include <pjsr/SectionBar.jsh>
#include <pjsr/StdButton.jsh>
#include <pjsr/StdIcon.jsh>
#include <pjsr/TextAlign.jsh>
#include "Bridge.jsh"

function ModelDialog(index)
{
   this.__base__ = Dialog;
   this.__base__();
   let dialog = this;
   let names = ["DetailRestoration", "NoiseReduction", "StarSeparation"];
   let operations = ["detail", "denoise", "stars"];
   let sections = new VerticalSizer;
   sections.spacing = 5;
   sections.margin = 8;
   sections.addSpacing(24);
   this.sizer = sections;
   this.setScaledMinWidth(404);
   this.windowTitle = "AstroRestore " + names[index];

   function heading(text)
   {
      sections.addSpacing(8);
      let label = new Label(dialog);
      label.text = "<b>" + text + "</b>";
      label.useRichText = true;
      sections.add(label);
   }

   function row(parent, controls)
   {
      let sizer = new HorizontalSizer;
      sizer.spacing = 6;
      controls.forEach(function(control) { sizer.add(control); });
      sizer.addStretch();
      parent.add(sizer);
   }

   function label(text, parent)
   {
      let control = new Label(parent || dialog);
      control.text = text;
      control.textAlignment = TextAlign_Right | TextAlign_VertCenter;
      control.setScaledFixedWidth(130);
      return control;
   }

   function check(text)
   {
      let control = new CheckBox(dialog);
      control.text = text;
      return control;
   }

   function numeric(parent, layout, text, value, low, high, precision, logarithmic)
   {
      let control = new NumericControl(parent);
      control.label.text = text + ":";
      control.label.setScaledFixedWidth(130);
      control.autoEditWidth = false;
      control.edit.setScaledFixedWidth(48);
      control.slider.setScaledMinWidth(185);
      control.slider.setRange(0, precision == 0 ? high - low : 200);
      control.setReal(precision != 0);
      control.setRange(low, high);
      control.setPrecision(precision);
      control.exponential = !!logarithmic;
      control.setValue(value);
      layout.add(control);
      return control;
   }

   function button(text, action, parent)
   {
      let control = new PushButton(parent || dialog);
      control.text = text;
      control.onClick = action;
      return control;
   }

   let model = new ComboBox(dialog);
   model.addItem(["Latest (ML 5)", "Latest (ML 3.1)", "ML 11"][index]);
   row(sections, [label("ML Version:"), model]);
   let makeArgs, stars = null;
   if (index == 0)
   {
      heading("Stellar Adjustments");
      let star = numeric(dialog, sections, "Sharpen Stars", 0.50, 0, 0.7, 2);
      let halo = numeric(dialog, sections, "Adjust Star Halos", 0.26, -0.5, 0.5, 2);
      heading("Nonstellar Adjustments");
      let auto = check("Automatic PSF");
      auto.checked = true;
      sections.add(auto);
      let psf = numeric(dialog, sections, "PSF Diameter (pixels)", 0, 0, 8, 1);
      let sharp = numeric(dialog, sections, "Sharpen Nonstellar", 0.50, 0, 1, 2);
      heading("Options");
      let correct = check("Correct Only");
      let lunar = check("Lunar/Planetary Mode");
      row(sections, [correct, lunar]);
      let saved = null;
      let update = function()
      {
         let mode = correct.checked || lunar.checked;
         if (mode && saved == null)
            saved = [star.value, halo.value, auto.checked, psf.value, sharp.value];
         if (!mode && saved != null)
         {
            star.setValue(saved[0]);
            halo.setValue(saved[1]);
            auto.checked = saved[2];
            if (lunar.enabled == false)
            {
               psf.setValue(saved[3]);
               sharp.setValue(saved[4]);
            }
            saved = null;
         }
         if (mode)
         {
            star.setValue(0);
            halo.setValue(0);
            auto.checked = correct.checked;
         }
         if (correct.checked)
            sharp.setValue(0);
         if (auto.checked)
            psf.setValue(0);
         star.enabled = halo.enabled = auto.enabled = !mode;
         sharp.enabled = lunar.enabled = !correct.checked;
         correct.enabled = !lunar.checked;
         psf.enabled = !auto.checked && !correct.checked;
      };
      auto.onCheck = correct.onCheck = lunar.onCheck = update;
      update();
      makeArgs = function()
      {
         let args = ["--sharpen-stars", String(star.value), "--adjust-halos", String(halo.value),
                     "--sharpen-nonstellar", String(sharp.value)];
         if (!auto.checked) args.push("--psf-diameter", String(psf.value));
         if (correct.checked) args.push("--correct-only");
         if (lunar.checked) args.push("--lunar-planetary");
         return args;
      };
   }
   if (index == 1)
   {
      heading("Options");
      let color = check("Intensity/Color Separation");
      let frequency = check("Frequency Separation");
      row(sections, [color, frequency]);
      heading("Denoise");
      let modeControls = [
         [numeric(dialog, sections, "Denoise", 1.00, 0, 1, 2)],
         [numeric(dialog, sections, "Denoise Intensity", 0.70, 0, 1, 2),
          numeric(dialog, sections, "Denoise Color", 0.80, 0, 1, 2)],
         [numeric(dialog, sections, "Denoise HF", 0.90, 0, 1, 2),
          numeric(dialog, sections, "Denoise LF", 0.90, 0, 1, 2)],
         [numeric(dialog, sections, "Denoise HF Intensity", 0.61, 0, 1, 2),
          numeric(dialog, sections, "Denoise HF Color", 0.81, 0, 1, 2),
          numeric(dialog, sections, "Denoise LF Intensity", 0.26, 0, 1, 2),
          numeric(dialog, sections, "Denoise LF Color", 0.59, 0, 1, 2)]
      ];
      let scale = numeric(dialog, sections, "HF/LF Scale (pixels)", 5, 1, 100, 1, true);
      let iterations = numeric(dialog, sections, "Iterations", 2, 1, 5, 0);
      let mode = function() { return Number(color.checked) + 2 * Number(frequency.checked); };
      let update = function()
      {
         modeControls.forEach(function(controls, i)
         {
            controls.forEach(function(control) { control.visible = i == mode(); });
         });
         scale.visible = frequency.checked;
         dialog.adjustToContents();
      };
      color.onCheck = frequency.onCheck = update;
      update();
      makeArgs = function()
      {
         let args = ["--iterations", String(iterations.value)];
         let selected = mode();
         let values = modeControls[selected].map(function(control) { return String(control.value); });
         if (selected == 0)
            return args.concat(["--strength", values[0]]);
         let order = [null, [0, 0, 1, 1], [0, 1, 0, 1], [0, 2, 1, 3]][selected];
         return args.concat(["--frequency-scale", String(scale.value), "--band-strengths"],
                            order.map(function(i) { return values[i]; }));
      };
   }
   if (index == 2)
   {
      heading("Options");
      stars = check("Generate Star Image");
      stars.checked = true;
      let unscreen = check("Unscreen Stars");
      stars.onCheck = function(checked)
      {
         unscreen.enabled = checked;
         if (!checked) unscreen.checked = false;
      };
      row(sections, [stars, unscreen]);
      makeArgs = function() { return unscreen.checked ? ["--stars-mode", "screen"] : []; };
   }

   let additional = new SectionBar(this);
   additional.setTitle("Additional Options");
   let extra = new Control(this);
   extra.sizer = new VerticalSizer;
   extra.sizer.spacing = 4;
   let overlap = numeric(extra, extra.sizer, "Tile Overlap", 0.20, 0, 0.5, 2);
   let device = new ComboBox(extra);
   let deviceIds = ["auto", "dml0", "dml1", "cpu"];
   ["Automatic", "DirectML 0", "DirectML 1", "CPU"].forEach(function(item) { device.addItem(item); });
   let fastestButton = button("Find Fastest", findFastest, extra);
   row(extra.sizer, [label("Compute Device:", extra), device, fastestButton]);
   additional.setSection(extra);
   additional.onToggleSection = function(bar, begin)
   {
      if (!begin) dialog.adjustToContents();
   };
   sections.add(additional);
   sections.add(extra);
   extra.hide();

   let script = #__FILE__;
   let bundledEngine = File.extractDrive(script) + File.extractDirectory(script) +
                       "/../dist/AstroRestoreModels/AstroRestoreModels.exe";
   let exe = Settings.read("AstroRestoreModels/Executable", DataType_String) || "";
   if (!File.exists(exe) && File.exists(bundledEngine))
      exe = bundledEngine;
   let models = Settings.read("AstroRestoreModels/Models", DataType_String) || "";
   let settings = button("Engine…", function()
   {
      let picker = new OpenFileDialog;
      picker.filters = [["Windows executable", ".exe"]];
      if (picker.execute())
      {
         exe = picker.fileName;
         Settings.write("AstroRestoreModels/Executable", DataType_String, exe);
      }
   });
   row(sections, [button("Apply", function() { dialog.ok(); }), settings,
                  button("Close", function() { dialog.cancel(); })]);
   this.adjustToContents();

   function engine()
   {
      let companion = exe.replace(/AstroRestore\.exe$/i, "AstroRestoreModels.exe");
      if (companion != exe && File.exists(companion)) exe = companion;
      if (!File.exists(exe)) throw new Error("Use Engine… to select AstroRestoreModels.exe.");
      return exe;
   }

   function findFastest()
   {
      try
      {
         let executable = engine();
         let args = ["benchmark", operations[index]];
         if (models.length) args = args.concat(["--models", models]);
         console.show();
         console.writeln("Finding the fastest compute device…");
         let worker = new ExternalProcess;
         worker.start(executable, args);
         if (!worker.waitForStarted(-1) || !worker.waitForFinished(-1) || worker.exitCode != 0)
            throw new Error(String(worker.stderr) || "The benchmark failed.");
         let report = JSON.parse(String(worker.stdout));
         device.clear();
         deviceIds = ["auto"];
         device.addItem("Automatic (" + report.fastest.name + ")");
         report.devices.forEach(function(item)
         {
            console.writeln(item.name + ": " +
                            (item.error ? item.error : item.msPerTile.toFixed(1) + " ms/tile"));
            deviceIds.push(item.device);
            device.addItem(item.name);
         });
         device.currentItem = deviceIds.indexOf(report.fastest.device);
         dialog.adjustToContents();
         console.writeln("Fastest: " + report.fastest.name);
      }
      catch (error)
      {
         new MessageBox(String(error), "Find Fastest", StdIcon_Error, StdButton_Ok).execute();
      }
   }

   this.run = function(view)
   {
      let executable = engine();
      let args = makeArgs().concat(["--overlap", String(overlap.value),
                                    "--device", deviceIds[device.currentItem]]);
      if (models.length) args = args.concat(["--models", models]);
      restoreView(view, executable, operations[index], args, stars != null && stars.checked).forEach(function(window)
      {
         window.show();
      });
   };
}

ModelDialog.prototype = new Dialog;

function launchAstroRestoreModel(index)
{
   try
   {
      let dialog = new ModelDialog(index);
      if (dialog.execute())
      {
         let window = ImageWindow.activeWindow;
         if (window.isNull) throw new Error("Open and select a grayscale or RGB image.");
         dialog.run(window.mainView);
      }
   }
   catch (error)
   {
      new MessageBox(String(error), "AstroRestore Models", StdIcon_Error, StdButton_Ok).execute();
   }
}
