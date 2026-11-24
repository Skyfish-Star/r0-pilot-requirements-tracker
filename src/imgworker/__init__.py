"""The isolated image worker (MOD-008, ADR-015).

Only ``imgworker.jobs`` imports Pillow. ``imgworker.protocol`` is shared with the app's socket
client (``attachments.imgclient``) and has no third-party import, so the app image needs no Pillow.
"""
