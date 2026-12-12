#include <pjsr/Sizer.jsh>
#include <pjsr/StdButton.jsh>
#include <pjsr/StdIcon.jsh>

(function()
{
   let module = "@MODULE@";
   let keys = "@KEYS@";
   let signature = module.replace(/\.dll$/i, ".xsgn");
   let dialog = new Dialog;
   dialog.windowTitle = "AstroRestore native module signing";
   let introduction = new Label(dialog);
   introduction.text = "Sign the Astro Refine native module for this PixInsight license.";
   introduction.wordWrapping = true;
   introduction.setScaledFixedWidth(540);
   let keyLabel = new Label(dialog);
   keyLabel.text = "Signing keys file (.xssk)";
   let keyPath = new Edit(dialog);
   keyPath.text = keys;
   let browse = new PushButton(dialog);
   browse.text = "Browse existing keys...";
   browse.onClick = function()
   {
      let picker = new OpenFileDialog;
      picker.filters = [["PixInsight secure signing keys", ".xssk"]];
      if (picker.execute()) keyPath.text = picker.fileName;
   };
   let passwordLabel = new Label(dialog);
   passwordLabel.text = "Key password (choose a new password if creating keys)";
   let password = new Edit(dialog);
   password.passwordMode = true;
   let create = new CheckBox(dialog);
   create.text = "Create a new local keys file if the selected file does not exist";
   create.checked = !File.exists(keys);
   let note = new Label(dialog);
   note.text = "Keep the keys file and password. Next, import this keys file using Edit > Local Signing Identity, "
             + "then install the module with Process > Modules > Install Modules.";
   note.wordWrapping = true;
   let sign = new PushButton(dialog);
   sign.text = "Sign module";
   sign.onClick = function()
   {
      if (password.text.length == 0 || keyPath.text.trim().length == 0)
      {
         new MessageBox("Enter a signing keys path and password.", "AstroRestore", StdIcon_Error, StdButton_Ok).execute();
         return;
      }
      dialog.ok();
   };
   let cancel = new PushButton(dialog);
   cancel.text = "Cancel";
   cancel.onClick = function() { dialog.cancel(); };
   let buttons = new HorizontalSizer;
   buttons.spacing = 8;
   buttons.addStretch();
   buttons.add(sign);
   buttons.add(cancel);
   dialog.sizer = new VerticalSizer;
   dialog.sizer.margin = 12;
   dialog.sizer.spacing = 8;
   for (let control of [introduction, keyLabel, keyPath, browse, passwordLabel, password, create, note])
      dialog.sizer.add(control);
   dialog.sizer.add(buttons);
   dialog.adjustToContents();
   if (!dialog.execute())
      return;
   try
   {
      keys = keyPath.text.trim();
      if (!File.exists(module))
         throw new Error("The prepared module is missing.");
      if (!File.exists(keys))
      {
         if (!create.checked)
            throw new Error("Select an existing keys file or enable creation.");
         Security.generateLocalSigningKeysFile(keys, new ByteArray(password.text));
      }
      Security.generateModuleSignatureFile(signature, module, [], keys, new ByteArray(password.text));
      password.text = "";
      new MessageBox("Module signed.\n\n1. Open Edit > Local Signing Identity...\n"
         + "2. Select this keys file and enter its password. Enable persistence.\n\n" + keys
         + "\n\n3. Open Process > Modules > Install Modules...\n"
         + "4. Search this directory and install AstroRestoreModels.\n\n"
         + File.extractDrive(module) + File.extractDirectory(module)
         + "\n\nThe processes will be under Process > AstroRefine.",
         "AstroRestore module signed", StdIcon_Information, StdButton_Ok).execute();
   }
   catch (error)
   {
      password.text = "";
      new MessageBox(String(error), "AstroRestore signing", StdIcon_Error, StdButton_Ok).execute();
   }
})();
