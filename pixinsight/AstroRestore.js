#feature-id AstroRestore : Utilities > AstroRestore
#feature-info Independent linear astronomical image restoration.

#include <pjsr/StdButton.jsh>
#include <pjsr/StdIcon.jsh>
#include <pjsr/DataType.jsh>
#include <pjsr/Sizer.jsh>
#include "Bridge.jsh"

function AstroRestoreDialog()
{
   this.__base__ = Dialog;
   this.__base__();
   let dialog = this;
   let exe = new Edit(this);
   exe.text = Settings.read("AstroRestore/Executable", DataType_String) || "";
   exe.setMinWidth(440);
   let browse = new PushButton(this);
   browse.text = "Browse…";
   browse.onClick = function()
   {
      let picker = new OpenFileDialog;
      picker.caption = "Select AstroRestore.exe";
      picker.filters = [["Windows executable", ".exe"]];
      if (picker.execute()) exe.text = picker.fileName;
   };
   let operation = new ComboBox(this);
   ["Deblur", "Denoise", "Separate stars"].forEach(function(item) { operation.addItem(item); });
   operation.currentItem = 0;
   let fwhm = new Edit(this);
   fwhm.text = "3.0";
   let strength = new Edit(this);
   strength.text = "0.8";
   let iterations = new Edit(this);
   iterations.text = "8";
   let scales = new Edit(this);
   scales.text = "3";
   let detection = new Edit(this);
   detection.text = "5.0";
   let screen = new CheckBox(this);
   screen.text = "Screen recomposition (normalized input)";

   function row(title, field, button)
   {
      let label = new Label(dialog);
      label.text = title;
      label.setMinWidth(140);
      let layout = new HorizontalSizer;
      layout.spacing = 8;
      layout.add(label);
      layout.add(field, 1);
      if (button) layout.add(button);
      return layout;
   }
   operation.onItemSelected = function(index)
   {
      fwhm.enabled = index != 1;
      strength.enabled = index != 2;
      iterations.enabled = index == 0;
      scales.enabled = index == 1;
      detection.enabled = index == 2;
      screen.enabled = index == 2;
   };
   operation.onItemSelected(0);
   let apply = new PushButton(this);
   apply.text = "Run on active image";
   apply.onClick = function() { dialog.ok(); };
   let cancel = new PushButton(this);
   cancel.text = "Cancel";
   cancel.onClick = function() { dialog.cancel(); };
   this.windowTitle = "AstroRestore Lab";
   this.sizer = new VerticalSizer;
   this.sizer.margin = 12;
   this.sizer.spacing = 8;
   this.sizer.add(row("Executable", exe, browse));
   this.sizer.add(row("Operation", operation));
   this.sizer.add(row("Gaussian FWHM (px)", fwhm));
   this.sizer.add(row("Strength (0–1)", strength));
   this.sizer.add(row("Iterations", iterations));
   this.sizer.add(row("Denoise scales", scales));
   this.sizer.add(row("Star threshold (sigma)", detection));
   this.sizer.add(screen);
   let buttons = new HorizontalSizer;
   buttons.spacing = 8;
   buttons.addStretch();
   buttons.add(cancel);
   buttons.add(apply);
   this.sizer.add(buttons);
   this.adjustToContents();
   this.run = function(source)
   {
      let flags = [
         ["--fwhm", fwhm.text, "--strength", strength.text, "--iterations", iterations.text],
         ["--strength", strength.text, "--scales", scales.text],
         ["--fwhm", fwhm.text, "--detection", detection.text]
      ];
      let index = operation.currentItem;
      let path = exe.text.trim();
      if (index == 2 && screen.checked) flags[index].push("--stars-mode", "screen");
      let outputs = restoreView(source, path, ["deblur", "denoise", "stars"][index], flags[index]);
      Settings.write("AstroRestore/Executable", DataType_String, path);
      outputs.forEach(function(window) { window.show(); });
   };
}

AstroRestoreDialog.prototype = new Dialog;

function main()
{
   try
   {
      let window = ImageWindow.activeWindow;
      if (window.isNull)
         throw new Error("Open and select a linear mono or RGB image.");
      let dialog = new AstroRestoreDialog;
      if (dialog.execute()) dialog.run(window.mainView);
   }
   catch (error)
   {
      new MessageBox(String(error), "AstroRestore", StdIcon_Error, StdButton_Ok).execute();
   }
}

main();
