"""aep2ec - convert Adobe After Effects projects (.aep) to EffectCraft (.ecproj).

The converter is intentionally split in two stages:

1. ``reader`` turns the AEP (read with py-aep) into a language-neutral scene
   description (plain Python data, also serialisable to JSON).
2. ``jsxgen`` turns that scene description into an EffectCraft build script
   (After Effects style JSX) which is executed by ``effectcraft-cli script``.

Using EffectCraft's own scripting engine to write the project keeps us clear of
its internal project format (ids, timebase, property trees) and makes the
conversion inspectable: the generated ``build.jsx`` can be edited and re-run.
"""

__version__ = "1.0.0"
SCHEMA = "aep2ec/1"
