"""V0688 ANP-KEY: one refusal of an ANP registration.

A refusal is a status and ONE fixed sentence. The sentence is always a string literal at the place that raises it (a test reads the source and
refuses a refusal that is built from anything else), so nothing the caller's host or the DID document said can reach the answer or the log.
"""
from __future__ import annotations


class AnpRefused(Exception):
    def __init__(self, status: int, sentence: str):
        super().__init__(sentence)
        self.status = status
        self.sentence = sentence
