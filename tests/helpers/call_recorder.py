import inspect


def bound_call_options(function, *args, **call_options):
    signature = inspect.signature(function)
    leading = (None,) if next(iter(signature.parameters), None) == "self" else ()
    bound = signature.bind(*leading, *args, **call_options)
    bound.apply_defaults()
    options = dict(bound.arguments)
    if leading:
        del options["self"]
    return options


class SingleCallRecorder:
    def __init__(self, wrapped=None):
        self.wrapped = wrapped
        self.calls = []

    def __call__(self, *args, **call_options):
        self.calls.append((args, call_options))
        if self.wrapped is None:
            return None
        return self.wrapped(*args, **call_options)

    @property
    def call_count(self):
        return len(self.calls)

    def assert_called_once(self, test_case, label="user action"):
        test_case.assertEqual(
            self.call_count,
            1,
            f"{label} should call its command once; calls={self.calls!r}",
        )
