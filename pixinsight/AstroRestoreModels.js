#feature-id AstroRestoreModels : Utilities > AstroRestore Models
#feature-info Detail Restoration, Noise Reduction and Star Separation panels for AstroRestore.

#include "ModelPanels.jsh"

let selector = new Dialog;
selector.windowTitle = "AstroRestore";
let product = new ComboBox(selector);
["DetailRestoration", "NoiseReduction", "StarSeparation"].forEach(function(name) { product.addItem(name); });
let open = new PushButton(selector);
open.text = "Open";
open.onClick = function() { selector.ok(); };
selector.sizer = new VerticalSizer;
selector.sizer.margin = 8;
selector.sizer.spacing = 6;
selector.sizer.add(product);
selector.sizer.add(open);
selector.adjustToContents();
if (selector.execute()) launchAstroRestoreModel(product.currentItem);
