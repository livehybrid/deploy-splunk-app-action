"""Answers with the app whose bin/ this file is in, read from its own path on disk."""
import os

import splunk.admin as admin

APP = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class WhoAmI(admin.MConfigHandler):
    def setup(self):
        pass

    def handleList(self, confInfo):
        confInfo["served_by"]["app"] = APP


if __name__ == "__main__":
    admin.init(WhoAmI, admin.CONTEXT_NONE)
