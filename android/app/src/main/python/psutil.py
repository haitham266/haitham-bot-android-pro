"""Tiny stand-in: the real package has no Android build and is only used for optional statistics."""
def cpu_percent(i=None): return 0.0
class _M: percent = 0.0
def virtual_memory(): return _M()
