# Oy

A meshable server for the Signal protocol. One binary on SQLite; any number of servers form one network through
[Murmuration](https://github.com/chriopter/Murmuration). The server sees only sealed envelopes, keys and blobs: what
a message holds is up to the clients.

One configuration file describes the whole behaviour: limits, name rules, envelope and file sizes, retention.

Status: planned. The code moves here from Yo's hub once that runs on Murmuration.
