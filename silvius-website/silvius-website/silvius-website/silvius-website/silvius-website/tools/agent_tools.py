"""
Lightweight helper utilities for the Silvius developer handoff.
This file intentionally small: helpers for verification code generation and simple analytics helpers.
"""

import random
import datetime


def gen_code(digits=6):
    return ''.join(random.choices('0123456789', k=digits))


def now_iso():
    return datetime.datetime.utcnow().isoformat()
