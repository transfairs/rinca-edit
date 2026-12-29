import os
import stat
import tempfile
import textwrap
import unittest

from qtedit import remote_dev


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(textwrap.dedent(text))
    return path


class SshTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name

    def test_config_hosts(self):
        config = write(os.path.join(self.root, "config"), """\
            # comment
            Host build build-alias
                HostName build.example.org
            Host *.internal !secret
            Host=web
            Include conf.d/*
            Include config
            """)
        write(os.path.join(self.root, "conf.d", "a"), "Host gpu # trailing\n  User me\nHost web\n")
        self.assertEqual(remote_dev.ssh_config_hosts(config), ["build", "build-alias", "web", "gpu"])
        self.assertEqual(remote_dev.ssh_config_hosts(os.path.join(self.root, "missing")), [])

    def test_argv(self):
        self.assertEqual(remote_dev.ssh_argv("me@box", "/srv/my app", port=2222, identity="/k"),
                         ["ssh", "-t", "-p", "2222", "-i", "/k", "me@box",
                          "cd '/srv/my app' 2>/dev/null; exec \"${SHELL:-/bin/sh}\" -l"])
        self.assertEqual(remote_dev.ssh_argv("box", port=22)[-2:], ["box", 'exec "${SHELL:-/bin/sh}" -l'])

    def test_uri(self):
        self.assertEqual(remote_dev.ssh_target_of_uri("sftp://me@box:2200/srv/x.py"),
                         ("me@box", 2200, "/srv/x.py", None))
        self.assertIsNone(remote_dev.ssh_target_of_uri("ftp://box/x"))
        self.assertIsNone(remote_dev.ssh_target_of_uri("/local/x"))

    def test_servers(self):
        from qtedit.remotefiles import ServerInfo
        servers = [ServerInfo(protocol="SFTP", alias="prod", hostname="p.example", username="me", path="/srv"),
                   ServerInfo(protocol="FTP", alias="old", hostname="ftp.example")]
        self.assertEqual(remote_dev.server_hosts(servers), [("prod", "me@p.example", None, "/srv")])


class DevContainerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)

    def test_find(self):
        self.assertEqual(remote_dev.find_devcontainer(self.root, stop=self.root), (None, None))
        config = write(os.path.join(self.root, ".devcontainer", "devcontainer.json"), "{}")
        os.makedirs(os.path.join(self.root, "src", "pkg"))
        self.assertEqual(remote_dev.find_devcontainer(os.path.join(self.root, "src", "pkg")), (self.root, config))
        other = os.path.join(self.root, "b")
        named = write(os.path.join(other, ".devcontainer", "python", "devcontainer.json"), "{}")
        self.assertEqual(remote_dev.find_devcontainer(other, stop=other), (other, named))

    def test_jsonc(self):
        path = write(os.path.join(self.root, "d.json"), """\
            {
              // the image
              "image": "mcr.microsoft.com/devcontainers/python:3", /* inline */
              "url": "http://example.org/a//b",
              "workspaceFolder": "/work/${localWorkspaceFolderBasename}",
              "forwardPorts": [8000, 8001,],
            }
            """)
        config = remote_dev.read_config(path)
        self.assertEqual(config["url"], "http://example.org/a//b")
        self.assertEqual(config["forwardPorts"], [8000, 8001])
        self.assertEqual(remote_dev.container_workspace(config, "/home/me/proj"), "/work/proj")
        self.assertEqual(remote_dev.container_workspace({}, "/home/me/proj/"), "/workspaces/proj")
        self.assertEqual(remote_dev.read_config(write(os.path.join(self.root, "bad.json"), "[1")), {})

    def test_argv(self):
        default = os.path.join(self.root, ".devcontainer", "devcontainer.json")
        named = os.path.join(self.root, ".devcontainer", "py", "devcontainer.json")
        self.assertEqual(remote_dev.up_argv("dc", self.root, default, rebuild=True),
                         ["dc", "up", "--workspace-folder", self.root, "--remove-existing-container"])
        self.assertEqual(remote_dev.up_argv("dc", self.root, named)[-2:], ["--config", named])
        self.assertEqual(remote_dev.exec_argv("dc", self.root, default)[:4],
                         ["dc", "exec", "--workspace-folder", self.root])

    def test_cli_and_engine(self):
        bin_dir = os.path.join(self.root, "node_modules", ".bin")
        tool = write(os.path.join(bin_dir, "devcontainer"), "#!/bin/sh\n")
        os.chmod(tool, os.stat(tool).st_mode | stat.S_IXUSR)
        self.assertEqual(remote_dev.find_cli(self.root, path=""), tool)
        self.assertIsNone(remote_dev.find_cli(None, path=""))
        engine = write(os.path.join(self.root, "bin", "docker"), """\
            #!/bin/sh
            case "$*" in
              *"devcontainer.local_folder=/here"*) echo abc123; echo def456;;
            esac
            """)
        os.chmod(engine, os.stat(engine).st_mode | stat.S_IXUSR)
        self.assertEqual(remote_dev.find_engine(path=os.path.dirname(engine)), engine)
        self.assertEqual(remote_dev.running_container(engine, "/here"), "abc123")
        self.assertIsNone(remote_dev.running_container(engine, "/elsewhere"))
        self.assertIsNone(remote_dev.running_container(os.path.join(self.root, "none"), "/here"))
        self.assertEqual(remote_dev.engine_exec_argv("docker", "abc", "/workspaces/p")[:6],
                         ["docker", "exec", "-it", "-w", "/workspaces/p", "abc"])
