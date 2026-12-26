"""OPC UA for the proxy: the rules (guard), the key handle (keys) and the connection (link) the `opcua` source and sink share.

This is no control loop and no safety function. A machine's control loops, its safety controller and its emergency stop
run on the machine and never wait for anything here; what this package reads is mission-level (a state, a parts counter,
the hash of the running program, an energy counter) and the only thing it can send is an advisory request to park, which
the machine's controller may refuse. The OPC UA library itself (asyncua) is an optional package the SDK never ships:
`pip install 'theprotocol-sdk[proxy-opcua]'`, imported only when a recipe names `opcua`.
"""
