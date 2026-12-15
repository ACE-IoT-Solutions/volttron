# -*- coding: utf-8 -*- {{{
# ===----------------------------------------------------------------------===
#
#                 Component of Eclipse VOLTTRON
#
# ===----------------------------------------------------------------------===
#
# Copyright 2023 Battelle Memorial Institute
#
# Licensed under the Apache License, Version 2.0 (the "License"); you may not
# use this file except in compliance with the License. You may obtain a copy
# of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
# WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
# License for the specific language governing permissions and limitations
# under the License.
#
# ===----------------------------------------------------------------------===
# }}}

import fcntl
import os

import gevent
from gevent.lock import Semaphore

from volttron.platform import get_home

from volttron.platform.agent import utils
from volttron.platform.agent.known_identities import CONTROL_CONNECTION
from volttron.platform.vip.agent import Agent as BaseAgent

class ControlConnection(object):
    def __init__(self, address, peer="control"):
        self.address = address
        self.peer = peer
        message_bus = utils.get_messagebus()
        allow_auth = utils.is_auth_enabled()
        self._agent_options = dict(
            address=self.address,
            enable_store=False,
            identity=CONTROL_CONNECTION,
            message_bus=message_bus,
            enable_channel=True,
            enable_auth=allow_auth
        )
        self._server = None
        self._greenlet = None
        self._lease_fd = None
        self._startup_lock = Semaphore(1)

    def _acquire_lease(self):
        # The router/auth configuration reserves one control.connection identity.
        # All local clients sharing this platform home must take turns using it.
        path = os.path.join(get_home(), ".control-connection.lock")
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
        try:
            if os.geteuid() == 0:
                owner = os.stat(get_home())
                os.fchown(fd, owner.st_uid, owner.st_gid)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    # Yield so callers' gevent timeouts and other connections
                    # in this process can release the identity or cancel.
                    gevent.sleep(0.05)
            self._lease_fd = fd
        except BaseException:
            os.close(fd)
            raise

    def _release_lease(self):
        if self._lease_fd is not None:
            fd, self._lease_fd = self._lease_fd, None
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    @property
    def server(self):
        with self._startup_lock:
            if self._greenlet is None:
                self._acquire_lease()
                try:
                    # BaseAgent.setup opens the socket during construction.
                    # Claim the identity BEFORE constructing it, not just run().
                    self._server = BaseAgent(**self._agent_options)
                    event = gevent.event.Event()
                    self._greenlet = gevent.spawn(self._server.core.run, event)
                    with gevent.Timeout(15, RuntimeError("Control connection did not complete VIP hello")):
                        while not event.wait(timeout=0.1):
                            if self._greenlet.ready():
                                self._greenlet.get()
                                raise RuntimeError("Control connection stopped before VIP hello")
                except BaseException:
                    self.kill()
                    raise
            return self._server

    def call(self, method, *args, **kwargs):
        return self.server.vip.rpc.call(self.peer, method, *args,
                                        **kwargs).get()

    def call_no_get(self, method, *args, **kwargs):
        return self.server.vip.rpc.call(self.peer, method, *args, **kwargs)

    def notify(self, method, *args, **kwargs):
        return self.server.vip.rpc.notify(self.peer, method, *args, **kwargs)

    def kill(self, *args, **kwargs):
        """Close the VIP transport before releasing its exclusive identity."""
        server, greenlet = self._server, self._greenlet
        try:
            if greenlet is not None:
                try:
                    server.core.stop(timeout=5)
                finally:
                    try:
                        greenlet.kill(*args, **kwargs)
                    finally:
                        socket = getattr(server.core, "socket", None)
                        if socket is not None:
                            socket.close(linger=0)
        finally:
            self._server = None
            self._greenlet = None
            self._release_lease()
