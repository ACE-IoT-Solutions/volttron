"""Local control clients must share the reserved identity without blocking gevent."""
from types import SimpleNamespace
from unittest.mock import Mock
import gevent
import pytest
from volttron.platform.control import control_connection as module

@pytest.fixture
def connections(tmp_path,monkeypatch):
    monkeypatch.setattr(module,'get_home',lambda:str(tmp_path))
    monkeypatch.setattr(module.utils,'get_messagebus',lambda:'zmq')
    monkeypatch.setattr(module.utils,'is_auth_enabled',lambda:False)
    def factory(**kwargs):
        def run(event):
            event.set();gevent.sleep(100)
        core=SimpleNamespace(run=run,stop=Mock(),socket=Mock())
        return SimpleNamespace(core=core)
    monkeypatch.setattr(module,'BaseAgent',factory)
    result=[module.ControlConnection('ipc://synthetic') for _ in range(2)]
    yield result
    for value in result:value.kill()

def test_simultaneous_clients_wait_cooperatively_and_resume(connections):
    first,second=connections
    first.server
    waiting=gevent.spawn(lambda:second.server)
    gevent.sleep(.12)
    assert not waiting.ready()
    first.kill()
    assert waiting.get(timeout=2) is second._server

def test_canceled_wait_does_not_steal_or_leak_lease(connections):
    first,second=connections
    first.server
    with pytest.raises(gevent.Timeout):
        with gevent.Timeout(.1):second.server
    assert second._lease_fd is None
    first.kill()
    assert second.server is not None

def test_dead_hello_releases_identity_for_next_client(connections,monkeypatch):
    first,second=connections
    with monkeypatch.context() as patch:
        patch.setattr(module,'BaseAgent',lambda **kwargs:SimpleNamespace(core=SimpleNamespace(run=lambda event:None,stop=Mock(),socket=Mock())))
        with pytest.raises(RuntimeError,match='before VIP hello'):first.server
    assert first._lease_fd is None
    assert second.server is not None

def test_socket_is_closed_before_unlock_and_kill_is_idempotent(connections,monkeypatch):
    first,_=connections
    first.server
    socket=first._server.core.socket
    release=first._release_lease
    def verify_release():
        socket.close.assert_called_once_with(linger=0)
        release()
    monkeypatch.setattr(first,'_release_lease',verify_release)
    first.kill()
    monkeypatch.setattr(first,'_release_lease',release)
    first.kill()


def test_constructor_cannot_open_another_socket_before_lease(connections,monkeypatch):
    first,second=connections
    original=module.BaseAgent
    factory=Mock(side_effect=original)
    monkeypatch.setattr(module,'BaseAgent',factory)
    assert first._server is None and second._server is None
    first.server
    waiting=gevent.spawn(lambda:second.server)
    gevent.sleep(.12)
    assert factory.call_count==1
    first.kill()
    waiting.get(timeout=2)
    assert factory.call_count==2


def test_router_accepts_reconnecting_identity_before_old_pipe_closes():
    """Exercise actual ROUTER setup with two transports sharing one identity."""
    import zmq
    from volttron.platform.vip.router import BaseRouter
    context=zmq.Context()
    class Router(BaseRouter):
        def setup(self):self.socket.bind('tcp://127.0.0.1:*')
    router=Router(context=context)
    router.start()
    first=context.socket(zmq.DEALER)
    second=context.socket(zmq.DEALER)
    try:
        endpoint=router.socket.getsockopt(zmq.LAST_ENDPOINT)
        for client in (first,second):
            client.setsockopt(zmq.IDENTITY,b'control.connection')
        first.connect(endpoint)
        first.send(b'old')
        assert router.socket.poll(2000)
        assert router.socket.recv_multipart()[-1]==b'old'
        second.connect(endpoint)
        second.send(b'new')
        assert router.socket.poll(2000),'Router retained the stale control pipe'
        assert router.socket.recv_multipart()[-1]==b'new'
        router.socket.send_multipart([b'control.connection',b'accepted'])
        assert second.poll(2000)
        assert second.recv()==b'accepted'
    finally:
        first.close(0);second.close(0);router.socket.close(0);context.term()
