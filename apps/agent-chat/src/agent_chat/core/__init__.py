"""What every layer uses and none of them owns: the settings, the database, the traces, and the format of the messages
that are stored and streamed. It must not import any layer: not `entrypoints`, `identity`, `run`, `context`, `gateways`
or `connectors`.
"""
