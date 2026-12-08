import re
import socket
import time

MAC_ADDRESS = "00:10:CC:4F:36:03"  # Replace with your ELM327 MAC
CHANNEL = 1

SENSOR_GROUPS = [
    ("Group 1: Motion & Load", [0x0C, 0x0D, 0x04]),
    ("Group 2: Throttle & Temps", [0x11, 0x0F, 0x05]),
    ("Group 3: Voltage & Baro", [0x42, 0x33]),
    ("Group 4: O2 Sensors (B1S1 / B2S1)", [0x14, 0x18]),
    ("Group 5: Equiv Ratio & Rel Throttle", [0x44, 0x45]),
]

PID_NAMES = {
    0x04: "Calculated Engine Load",
    0x05: "Engine Coolant Temp",
    0x0B: "Intake Manifold Pressure",
    0x0C: "Engine RPM",
    0x0D: "Vehicle Speed",
    0x0F: "Intake Air Temp",
    0x11: "Throttle Position",
    0x14: "O2_B1S1 (Bank 1 Sensor 1)",
    0x18: "O2_B2S1 (Bank 2 Sensor 1)",
    0x33: "Absolute Barometric Pressure",
    0x42: "Control Module Voltage",
    0x44: "COMMANDED_EQUIV_RATIO",
    0x45: "RELATIVE_THROTTLE_POS",
}


class ELM327RFCOMM:

  def __init__(self, mac: str, channel: int = 1, timeout: float = 3.0):
    self.mac = mac
    self.channel = channel
    self.timeout = timeout
    self.sock: socket.socket | None = None

  def connect(self):
    self.sock = socket.socket(
        socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM
    )
    self.sock.settimeout(self.timeout)
    self.sock.connect((self.mac, self.channel))
    self._init_elm()

  def close(self):
    if self.sock:
      try:
        self.sock.close()
      finally:
        self.sock = None

  def send_cmd(self, cmd: str, wait: float = 0.05) -> str:
    if not self.sock:
      raise RuntimeError("Socket is not connected")
    self.sock.sendall((cmd.strip() + "\r").encode("ascii"))

    chunks: list[str] = []
    deadline = time.monotonic() + self.timeout
    while time.monotonic() < deadline:
      try:
        data = self.sock.recv(1024)
        if not data:
          break
        text = data.decode("ascii", errors="ignore")
        chunks.append(text)
        if ">" in text:
          break
      except socket.timeout:
        break
      time.sleep(wait)

    raw = "".join(chunks)
    lines = [
        line.strip()
        for line in raw.replace("\r", "\n").split("\n")
        if line.strip() and line.strip() != ">"
    ]
    return "\n".join(lines)

  def _init_elm(self):
    for cmd, pause in [
        ("ATZ", 0.8),
        ("ATE0", 0.1),
        ("ATL0", 0.1),
        ("ATS0", 0.1),
        ("ATSP0", 0.2),
    ]:
      self.send_cmd(cmd, wait=pause)


def parse_multi_pid_response(resp: str) -> dict[int, list[int]]:
  """Parses '41 <PID> <bytes...>' segments from a Mode 01 response."""
  results: dict[int, list[int]] = {}
  for line in resp.upper().splitlines():
    line = line.strip()
    if not line or any(tok in line for tok in ("NODATA", "ERROR", "?")):
      continue
    compact = re.sub(r"[^0-9A-F]", "", line)
    i = 0
    while i <= len(compact) - 4:
      if compact[i : i + 2] == "41":
        pid = int(compact[i + 2 : i + 4], 16)
        j = i + 4
        data_bytes: list[int] = []
        while j + 1 < len(compact):
          if (j - (i + 4)) >= 2 and compact[j : j + 2] == "41":
            break
          data_bytes.append(int(compact[j : j + 2], 16))
          j += 2
        results[pid] = data_bytes
        i = j
      else:
        i += 2
  return results


def decode_pid(pid: int, b: list[int]) -> str:
  if not b:
    return "No data"
  if pid == 0x04 and len(b) >= 1:
    return f"{b[0] * 100 / 255:.1f} %"
  if pid == 0x05 and len(b) >= 1:
    return f"{b[0] - 40} °C"
  if pid == 0x0B and len(b) >= 1:
    return f"{b[0]} kPa"
  if pid == 0x0C and len(b) >= 2:
    return f"{((b[0] * 256) + b[1]) / 4:.1f} RPM"
  if pid == 0x0D and len(b) >= 1:
    return f"{b[0]} km/h"
  if pid == 0x0F and len(b) >= 1:
    return f"{b[0] - 40} °C"
  if pid == 0x11 and len(b) >= 1:
    return f"{b[0] * 100 / 255:.1f} %"
  if pid in (0x14, 0x18) and len(b) >= 1:
    volts = b[0] / 200.0
    if len(b) >= 2 and b[1] != 0xFF:
      stft = (b[1] * 100.0 / 128.0) - 100.0
      return f"{volts:.3f} V (STFT: {stft:+.2f} %)"
    return f"{volts:.3f} V"
  if pid == 0x33 and len(b) >= 1:
    return f"{b[0]} kPa"
  if pid == 0x42 and len(b) >= 2:
    return f"{((b[0] * 256) + b[1]) / 1000.0:.2f} V"
  if pid == 0x44 and len(b) >= 2:
    equiv = ((b[0] * 256) + b[1]) / 32768.0
    return f"{equiv:.3f} λ"
  if pid == 0x45 and len(b) >= 1:
    return f"{b[0] * 100.0 / 255.0:.1f} %"
  return "Raw: " + " ".join(f"{x:02X}" for x in b)


def query_group(elm: ELM327RFCOMM, pids: list[int]) -> dict[int, list[int]]:
  cmd = "01" + "".join(f"{p:02X}" for p in pids)
  resp = elm.send_cmd(cmd)
  parsed = parse_multi_pid_response(resp)

  if not parsed or any(p not in parsed for p in pids):
    for pid in pids:
      if pid not in parsed:
        single_resp = elm.send_cmd(f"01{pid:02X}")
        single_parsed = parse_multi_pid_response(single_resp)
        if pid in single_parsed:
          parsed[pid] = single_parsed[pid]
  return parsed


def main():
  elm = ELM327RFCOMM(MAC_ADDRESS, CHANNEL)
  cmd_start: float | None = None
  try:
    print(f"Connecting to ELM327 {MAC_ADDRESS} (ch {CHANNEL})...")
    elm.connect()
    print("ELM327:", elm.send_cmd("ATI"))

    # Start timer right before running the grouped sensor commands
    cmd_start = time.perf_counter()

    for group_name, pids in SENSOR_GROUPS:
      print(f"\n--- {group_name} ---")
      main_start = time.perf_counter()
      data_map = query_group(elm, pids)
      for pid in pids:
        label = PID_NAMES.get(pid, f"PID 0x{pid:02X}")
        val_str = decode_pid(pid, data_map.get(pid, []))
        print(f"  [01{pid:02X}] {label:<32}: {val_str}")
      print(f"Total main() execution time: {time.perf_counter() - main_start:.3f} s")
  except OSError as e:
    print("Bluetooth / socket error:", e)
  finally:
    if cmd_start is not None:
      elapsed = time.perf_counter() - cmd_start
      print(f"\nTotal time taken for sensor commands: {elapsed:.3f} s")
    elm.close()


if __name__ == "__main__":
  main()
