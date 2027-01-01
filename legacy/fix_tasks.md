Part 1 — Bugs & Issues
Critical Bugs (will crash or silently produce wrong results)
1. Division by zero in calculate_dynamic_overlap (both copies)
Both SDx4_Upscaler_Class.py:342 and SDx4_MainV2.py:262 share identical logic. When the image dimension fits within a single patch, blocks == 1 → num_of_overlaps = blocks - 1 = 0 → overlap = hangover / num_of_overlaps is a ZeroDivisionError. Any small image (≤128px in one dimension) will crash.

2. SDx4Upscaler — device comparison always fails for CUDA optimisations
In SDx4_Upscaler_Class.py:90, self.device is a torch.device object. The checks if xformers and self.device == "cuda" compare it against a plain string, which is always False. xFormers, CPU offload, and attention slicing are therefore never enabled, even when the user requests them. Fix: use self.device.type == "cuda".

3. check_online_for_updates — wrong json function used
In SDx4_MainV2.py:1156, json_load is aliased from json.load, which expects a file-like object. It is called with text_content, a plain str. This raises AttributeError: 'str' object has no attribute 'read' whenever the user checks for updates. Should use json.loads.

4. Upscale cancel is entirely non-functional
In SDx4_Upscaler_Class.py:260, the interrupt logic is commented out:

    #if self.interupt_requested:
    #    self.pipeline._interrupt = True

cancel_upscale() in the GUI sets interupt_requested = True, but it is never checked. Cancelling does nothing — the model keeps running until all tiles finish.

5. blend_mode parameter is silently dropped
FileProcessingThread.initialize_upscale_job accepts blend_mode but never stores it (self.blend_mode is never assigned). The run() method then calls upscaler.upscale() without passing blend_mode. The user's blend mode selection is permanently ignored.

6. update_progress_bars — operator precedence bug
In SDx4_MainV2.py:1575:

    image_percentage = int((image_num-1 / total_images) * 100)

Python evaluates 1 / total_images first (e.g. 0.2 for 5 images), then subtracts from image_num. The result is a nonsense floating-point value, not a percentage. Should be ((image_num - 1) / total_images) * 100.

7. blend_images — alpha computed but never used
In SDx4_Upscaler_Class.py:363, alpha is created from the overlay but then completely discarded. The blending modes other than "normal" also apply ImageChops operations to the full images (not cropped regions), then paste back at position — producing incorrect compositing results.

8. Pillow ≥9.2 methods used with Pillow 8.2 in requirements
requirements.txt pins Pillow==8.2.0. The blending code calls ImageChops.overlay, ImageChops.soft_light, and ImageChops.hard_light, which were only added in Pillow 9.2. Installing from requirements.txt produces a broken environment.

9. diffusers==0.1.0 in requirements — StableDiffusionUpscalePipeline does not exist in that version
The requirements file specifies an extremely old diffusers version that predates the StableDiffusionUpscalePipeline class entirely. The requirements.txt is effectively non-functional.

Correctness Bugs
10. remove_selected_list_item — wrong row index after takeItem
In SDx4_MainV2.py:1388, takeItem is called first, shifting the selection, and then currentRow() is called — returning a potentially different index into processing_file_list. The file removed from the backend may not match the one removed from the display. Fix: capture the row index before calling takeItem.

11. ImageWidget.resizeEvent — AttributeError before first setPixmap
resizeEvent in SDx4_MainV2.py:58 uses self.aspect_ratio, which is only set inside setPixmap. If a resize event fires before any image is set (which Qt can do during layout), it will raise AttributeError. Needs a guard: if not hasattr(self, 'aspect_ratio'): return.

12. refresh_plot_data — early return leaves pixmap un-cleared
When image_input is None, the method creates image_pixmap = QPixmap() then immediately returns — the self.image_label.setPixmap(image_pixmap) call at the bottom is never reached. The image label is never cleared visually.

13. FileHandlingThread.add_folder — no file extension filtering
In SDx4_MainV2.py:112, all files in the folder are passed to Image.open() regardless of type. Non-image files (.txt, .db, etc.) will raise an unhandled exception.

14. ModelDownloadthread.run() — bare except
The bare except: in SDx4_MainV2.py:90 swallows everything including SystemExit and KeyboardInterrupt. Should be except Exception:.

15. ThemeDesigner.load_theme / lock_color — i may be unbound
In lock_color, the loop for i, key in enumerate(...): if sender_name.lower() in key.lower(): break will leave i pointing at the wrong index (last iteration) if no match is found, rather than raising a clear error.

16. UpscalePreviewThread.update_preview_tile — unsynchronised cross-thread data access
This thread reads directly from self.file_handling_thread.processing_file_list (and calls visualize_patches on the preview image) while the main thread can concurrently add or remove entries. No lock is used — potential race condition and list index corruption.

17. initialise_avalible_theme_list — crashes if "default" folder is missing
self.avalible_themes.remove("default") raises ValueError if the folder is absent. Should use list.discard (converted to a set) or an existence check.

18. callback method signature — deprecated diffusers API
The def callback(self, iter, t, latents) signature in SDx4_Upscaler_Class.py:447 is the old diffusers <0.20 style. Newer versions use callback_on_step_end. Depending on the actual installed version, this may raise a TypeError at runtime.

Minor Bugs / Code Quality
19. QPixmap imported twice — from PyQt6.QtGui import QPixmap appears on two separate import lines in SDx4_MainV2.py:14.

20. debug print statements throughout production code — print("resize event") fires on every window resize; print("Unlocked") fires on every randomise/lock action in the theme designer; print("File processing finished/stopped") are in the main callback. These should all be removed or converted to proper logging calls.

21. ModelDownloadthread default argument evaluated at class definition time
def __init__(self, model_folder=resource_path("App_Data\\model\\")) — resource_path is called once when the class is defined. Under PyInstaller, sys._MEIPASS is not yet set at that point, so the path will be wrong for the default parameter.

22. visualize_patches in SDx4Upscaler calls plt.show() — this is running inside a background QThread. Calling matplotlib.pyplot.show() from a non-main thread will either block indefinitely or crash depending on the backend.

23. update_preview_tile re-draws all patch borders on every tile update — visualize_patches is called on the full preview every time a single tile completes, re-drawing all borders. As the number of completed tiles grows, this becomes increasingly expensive for no gain.

Part 2 — Low-Hanging Fruit Performance Optimisations
1. Cache SVG icon rendering in set_icons_color
Every theme or mode change triggers set_icons_color, which opens every SVG file from disk, parses it as a DOM document, and re-renders every icon into a QPixmap. The SVG shapes never change — only the stroke colour does. Cache a dict of {(svg_path, color_hex): QPixmap} and skip re-rendering when the same path+colour was already rendered.

2. Cache CSS and theme JSON in set_theme
set_theme reads mainStylesheet.css and the theme JSON from disk on every call (including every time the theme designer emits a preview signal). Read both files once on startup into instance variables. Only reload them on an explicit user action (theme change or save), not on every preview emission.

3. Move image loading off the main thread in FileHandlingThread
FileHandlingThread is a QThread that is never start()-ed. All Image.open(), copy, and resize calls run synchronously on the GUI thread. For large images this freezes the UI. Either add a run() method with a work queue, or use QThreadPool/concurrent.futures for each add operation.

4. Do not keep full PIL Image objects in processing_file_list
file_info_dict["input_file"] stores the full-resolution Image object. The upscaler re-opens the file from disk anyway via Image.open(local_image_path). This copy in memory is never used by the processing pipeline. Remove it to reduce RAM usage proportional to the number of queued images.

5. Generate a bounded thumbnail for the preview instead of a 4× NEAREST upscale
preview_image = preview_image.resize((image.width * 4, image.height * 4), Image.NEAREST) creates a full 4× preview for every queued image and holds it in RAM. Since this is only used for the display panel, generating a thumbnail capped at e.g. 800×800 would reduce memory by an order of magnitude for typical inputs.

6. Avoid re-processing all unchanged color buttons in init_color_picker_button_colors
Every randomise or lock action rebuilds all 20 color swatch buttons. When only one color changes, only that button needs a setStyleSheet update. This is minor in terms of absolute time but could be made more targeted.

7. Read the config JSON once per session in set_theme
set_theme opens config.json, reads it, modifies one key, and writes it back on every single theme change. This includes while the left-menu is animated (it fires currentTextChanged during programmatic setCurrentText calls). The config should be flushed only when the user explicitly changes a setting, not on every rendering pass.