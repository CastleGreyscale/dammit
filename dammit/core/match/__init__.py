"""Matching (M3): take the scratch audio of an AV generation and upgrade it from the library.

    source → separate (dialogue | effects) → detect events → CLAP-match each event
    against the index → review → render (keep / swap in the library sound /
    generate a variation of it with LTX-2.5)
"""
