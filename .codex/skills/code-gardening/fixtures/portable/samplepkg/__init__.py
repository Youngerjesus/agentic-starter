from .worker import process


def execute(value: int) -> int:
    return process(value)
