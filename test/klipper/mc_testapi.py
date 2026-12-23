# Test-only (not shipped): Klipper's API socket in batch mode.
#
# Klipper does not open its API socket when it reads G-code from a file
# (batch mode). This module opens one anyway, so the MotionCal service can be
# tested against a real Klipper host: [mc_testapi] path: /tmp/kapi.sock


class _Args:
    def __init__(self, printer, path):
        self.printer = printer
        self.path = path

    def get_reactor(self):
        return self.printer.get_reactor()

    def register_event_handler(self, *a):
        return self.printer.register_event_handler(*a)

    def get_start_args(self):
        args = dict(self.printer.get_start_args())
        args.pop("debuginput", None)
        args["apiserver"] = args["apiserver_file"] = self.path
        return args

    def __getattr__(self, name):
        return getattr(self.printer, name)


class TestAPI:
    def __init__(self, config):
        import webhooks
        printer = config.get_printer()
        path = config.get("path", "/tmp/kapi.sock")
        wh = printer.lookup_object("webhooks")
        self.server = webhooks.ServerSocket(wh, _Args(printer, path))
        # tell MotionCal where it is
        sa = printer.get_start_args()
        sa["apiserver"] = sa["apiserver_file"] = path


def load_config(config):
    return TestAPI(config)
