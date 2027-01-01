# Engine protocol

The app starts `python -m sdx4 serve` and exchanges JSON with it, one message
per line, over stdin and stdout. Logs go to stderr. Closing stdin ends the engine.

```
→ {"id": 1, "method": "files.scan", "params": {"paths": ["C:\\Photos"]}}
← {"id": 1, "result": {"images": [...], "skipped": [...]}}
← {"id": 2, "error": "photo.png could not be found."}
← {"event": "item.progress", "data": {"id": "image-1", "fraction": 0.25, ...}}
```

Error texts are written to be shown to the user. Parameter and result types are
in `app/src/engine.ts`; the engine validates them in `engine/src/sdx4/service.py`.

| Method | Does |
|---|---|
| `hello`, `device` | Engine version; the GPU or CPU in use |
| `settings.get`, `settings.set` | Reads and stores settings |
| `models.list`, `.download`, `.cancel`, `.remove` | Model management; downloads report through `model.*` events |
| `files.scan` | Expands folders, returns image sizes and unreadable files |
| `image.open` | Preview of an image, up to 1600 px |
| `image.view` | Part of an image at screen resolution, for zooming |
| `job.start` | Upscales a list of images; reports through `item.*` and `job.*` events |
| `job.blend` | Saves finished images again with another blend, without upscaling them again |
| `job.test` | Upscales one small area; ends with a `test.*` event |
| `job.pause`, `.resume`, `.cancel` | Take effect at the next tile or diffusion step |

One job runs at a time. If cancelling takes longer than eight seconds, the app
kills the engine and starts a new one.
