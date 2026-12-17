import os
import select
import pty
import time
import threading

from beatbox_protocol import BeatBoxMessage
from beatbox_protocol.crc import crc8


class MockDevice:
    def __init__(self):
        master_fd, slave_fd = pty.openpty()
        print("Requesting device path...")
        # self.device_path = os.ttyname(master_fd)
        self.slave_path = os.ttyname(slave_fd)
        # print(f"Device path: {self.device_path}")
        self.baud_rate = 115200  # 921600 for v3
        self.serial_timeout = 2
        self.fd = master_fd
        print(f'Setting up serial port with baud rate {self.baud_rate} and timeout {self.serial_timeout}')
        # self.port = serial.Serial(self.device_path, baudrate=self.baud_rate, timeout=self.serial_timeout)
        self.stop_flag = False
        self.rx_buffer = b''
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.pin_states = [0] * 11
        self.received = []          # BeatBoxMessage objects, in arrival order

    def _run(self):
        while not self.stop_flag:
            try:
                # Poll so close() can stop the thread: a bare os.read blocks forever.
                ready, _, _ = select.select([self.fd], [], [], 0.1)
                if not ready:
                    continue
                data = os.read(self.fd, 128)
                if data:
                    self.rx_buffer += data
                    # Split on newlines
                    while b'\n' in self.rx_buffer:
                        line, self.rx_buffer = self.rx_buffer.split(b'\n', 1)
                        line = line.strip()
                        if line:
                            self._handle_line(line)
            except OSError:
                # If the master_fd is closed or no data
                pass

            time.sleep(0.01)  # avoid busy loop

    def _handle_line(self, line):
        print(f'{self.__class__.__name__} received: "{line}"')
        message = BeatBoxMessage.from_bytes(line)
        self.received.append(message)
        if message.command == 'ready':
            self.send(b'ready:00')
        elif message.command == 'set':
            self.acknowledge(message)
            self.send_state(message)
        elif message.command == 'wait':
            self.acknowledge(message)
            time.sleep(1)
        else:
            print("Unknown command:", message.command)
        time.sleep(0.1)

    def send_framed(self, command: str, payload: str = '', data_type: str = 's'):
        """Frame a line the way MAIN does (bb_v2_comm._build_framed)."""
        msg = f'{command}:{data_type}{payload}'
        self.send(f'{msg}{crc8(msg.encode()):02x}')

    def send(self, bytes_str: str | bytes):
        if isinstance(bytes_str, str):
            bytes_str = bytes_str.encode('utf-8')
        if not bytes_str.endswith(b'\n'):
            bytes_str += b'\n'
        print(f'{self.__class__.__name__} sending: "{bytes_str}"')
        os.write(self.fd, bytes_str)

    def acknowledge(self, message):
        # MAIN: ack:s<seq><command>[_from<old output word>]<crc>
        self.send_framed('ack', f'{message.sequence:02x}{message.command}')

    def send_state(self, message):
        print(f'Changing pins from {self.pin_states} to {message.payload}')
        self.pin_states = message.payload
        # MAIN: done:s<seq of the set><crc>
        self.send_framed('done', f'{message.sequence:02x}')

    def close(self):
        self.stop_flag = True
        self.thread.join(timeout=2)
        # if self.fd.is_open:
        #     self.fd.close()

# Usage:
# device = MockArduino()
# print("Connect your real app to:", device.device_path)
# ... test your communication ...
# device.close()