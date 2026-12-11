import re
import socket
import time

MAC_ADDRESS = "00:10:CC:4F:36:03"  # Replace with your ELM327 MAC address
CHANNEL = 1

SENSOR_GROUPS = [
    ("Group 1:", [0x0C, 0x33]),
    ("Group 2:", [0x11, 0x0F, 0x05]),
    ("Group 3:", [0x42, 0x04]),
    ("Group 4:", [0x14, 0x18]),
    ("Group 5:", [0x44, 0x45, 0x0D]),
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

  def __init__(self, mac: str, channel: int = 1, timeout: float = 5.0):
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

  def send_cmd(self, cmd: str, init_pause: float = 0.00) -> str:
    if not self.sock:
      raise RuntimeError("Socket is not connected")
    self.sock.sendall((cmd.strip() + "\r").encode("ascii"))
    if init_pause > 0:
      time.sleep(init_pause)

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

    lines = [
        line.strip()
        for line in "".join(chunks).replace("\r", "\n").split("\n")
        if line.strip() and line.strip() != ">"
    ]
    return "\n".join(lines)

  def _init_elm(self):
    # Tighten ELM327 formatting & timing for faster RFCOMM round-trips
    init_cmds = [
        ("ATZ", 0.5),
        ("ATE0", 0.02),
        ("ATL0", 0.02),
        ("ATS0", 0.02),
        ("ATH0", 0.02),
        ("ATAT1", 0.02),
        ("ATST1A", 0.02),
        ("ATSP0", 0.05),
    ]
    for cmd, pause in init_cmds:
      resp = self.send_cmd(cmd, init_pause=pause)
      print(f"  [INIT] {cmd:<6} -> {resp or 'OK'}")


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


def query_group(elm: ELM327RFCOMM, pids: list[int]) -> tuple[dict[int, list[int]], bool]:
  """Returns (parsed_pids, used_fallback)."""
  # cmd = "01" + "".join(f"{p:02X}" for p in pids)
  # resp = elm.send_cmd(cmd)
  parsed = {}
  # used_fallback = False
  #
  # print("Grouo parse value ", parsed)

  # if not parsed:
  # used_fallback = True
  for pid in pids:
    # if pid not in parsed:
    single_resp = elm.send_cmd(f"01{pid:02X}")
    single_parsed = parse_multi_pid_response(single_resp)
    if pid in single_parsed:
      parsed[pid] = single_parsed[pid]
  return parsed, True


def main():
  elm = ELM327RFCOMM(MAC_ADDRESS, CHANNEL)
  groups_start: float | None = None
  try:
    print(f"Connecting to ELM327 {MAC_ADDRESS} (ch {CHANNEL})...")
    elm.connect()
    print("ELM327 Version:", elm.send_cmd("ATI"))
    print("Protocol:", elm.send_cmd("ATDP"))

    groups_start = time.perf_counter()
    for group_name, pids in SENSOR_GROUPS:
      g_start = time.perf_counter()
      data_map, used_fallback = query_group(elm, pids)
      g_ms = (time.perf_counter() - g_start) * 1000.0
      mode_tag = "fallback single-PID" if used_fallback else "grouped"

      print(f"\n--- {group_name} [{mode_tag} | {g_ms:.1f} ms] ---")
      for pid in pids:
        label = PID_NAMES.get(pid, f"PID 0x{pid:02X}")
        val_str = decode_pid(pid, data_map.get(pid, []))
        print(f"  [01{pid:02X}] {label:<32}: {val_str}")

  except OSError as e:
    print("Bluetooth / socket error:", e)
  finally:
    if groups_start is not None:
      total_s = time.perf_counter() - groups_start
      print(f"\nTotal time for all sensor groups: {total_s:.3f} s")
    elm.close()


if __name__ == "__main__":
  main()
