# Archived: SDx4 v0.9.1 (PyQt6)

This is the original application, unchanged, kept as a fallback and a reference.
Nothing in `engine/` or `app/` imports from here. The last commit with these
files at the repository root is `f71d841`.

To run from source it still needs files that were never in the repository:

- `GUI/SDx4_interface.ui` (main window layout)
- `resources_rc.py` (compiled Qt resources)
- `App_Data/icons/`

`requirements.txt` also cannot be installed as written (`tranformers` is a typo,
PyQt6 6.1.2 was never released, and diffusers 0.1.0 has no upscale pipeline).
Known bugs are listed in `fix_tasks.md`.
