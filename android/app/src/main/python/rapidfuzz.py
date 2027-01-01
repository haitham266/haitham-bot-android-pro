"""Tiny stand-in for the one function the MetaApi SDK uses."""
from difflib import SequenceMatcher as _S


class fuzz:
    @staticmethod
    def ratio(a, b):
        return _S(None, a, b).ratio() * 100
