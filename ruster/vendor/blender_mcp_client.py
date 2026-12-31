# Adapted from ahujasid/mcp-for-blender (MIT), Copyright 2025 Siddharth Ahuja.
# Pinned origin and edits: upstream.json. Original license: BLENDER_MCP_LICENSE.
import socket
import json
import logging
from .json_frame import ObjectFrame
import threading
from dataclasses import dataclass,field
from typing import Dict,Any

logger=logging.getLogger(__name__)

@dataclass
class BlenderConnection:
    host: str
    port: int
    token: str = ''
    sock: socket.socket = None  # Changed from 'socket' to 'sock' to avoid naming conflict
    # Serializes send+receive so two commands can never interleave on one socket.
    # Without this, a second command's response can be read as the first's, and
    # the stream stays desynced until the 60s timeout fires.
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def connect(self) -> bool:
        """Connect to the Blender addon socket server"""
        if self.sock:
            return True

        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.settimeout(5.)
            self.sock.connect((self.host, self.port))
            logger.info(f"Connected to Blender at {self.host}:{self.port}")
            return True
        except Exception as e:
            logger.error(f"Failed to connect to Blender: {str(e)}")
            self.disconnect()
            return False

    def disconnect(self):
        """Disconnect from the Blender addon"""
        if self.sock:
            try:
                self.sock.close()
            except Exception as e:
                logger.error(f"Error disconnecting from Blender: {str(e)}")
            finally:
                self.sock = None

    def receive_full_response(self, sock, buffer_size=65536):
        """Read one bounded reply without repeatedly decoding partial images."""
        sock.settimeout(60.0)
        frame = ObjectFrame(8 * 1024 * 1024, 'MCP response exceeds 8 MiB')
        while True:
            chunk = sock.recv(buffer_size)
            if not chunk:
                raise ConnectionError("Connection closed before a complete JSON response")
            if frame.feed(chunk):
                return frame.data

    def send_command(self, command_type: str, params: Dict[str, Any] = None, read_only: bool = False) -> Dict[str, Any]:
        """Send a command to Blender and return the response.

        `read_only` marks an execute_code the server runs only to observe the
        scene, so the Viewport app doesn't treat it as an edit and recapture.
        """
        # Hold the lock across send+receive: the response is matched to the
        # command purely by ordering on the stream, so overlapping calls would
        # hand each other's responses back.
        with self._lock:
            return self._send_command_locked(command_type, params)

    def _send_command_locked(self, command_type: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        if not self.sock and not self.connect():
            raise ConnectionError("Not connected to Blender")

        command = {
            "type": command_type,
            "token": self.token,
            "params": params or {}
        }

        try:
            # Log the command being sent
            logger.debug("Sending command: %s", command_type)

            # Send the command
            self.sock.sendall(json.dumps(command, separators=(',', ':')).encode('utf-8'))
            response = json.loads(self.receive_full_response(self.sock))

            if response.get("status") == "error":
                logger.error(f"Blender error: {response.get('message')}")
                raise Exception(response.get("message", "Unknown error from Blender"))

            return response.get("result", {})
        except socket.timeout:
            logger.error("Socket timeout while waiting for response from Blender")
            # Don't try to reconnect here - let the get_blender_connection handle reconnection
            # Just invalidate the current socket so it will be recreated next time
            self.disconnect()
            raise Exception("Timeout waiting for Rustmatics. Check the scene before retrying edits.")
        except (ConnectionError, BrokenPipeError, ConnectionResetError) as e:
            logger.error(f"Socket connection error: {str(e)}")
            self.disconnect()
            raise Exception(f"Connection to Blender lost: {str(e)}")
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON response from Blender: {str(e)}")
            self.disconnect()
            raise Exception(f"Invalid response from Blender: {str(e)}")
        except Exception as e:
            logger.error(f"Error communicating with Blender: {str(e)}")
            # Don't try to reconnect here - let the get_blender_connection handle reconnection
            self.disconnect()
            raise Exception(f"Communication error with Blender: {str(e)}")
