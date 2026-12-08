import importlib
import json
import threading
import time
import tkinter as tk
import traceback

import obd
from obd_connector import Async
import os
import pty
import select
import socket
from themes import ThemeSelectorUI

def load_dashboard_class(module_name):
    """Import OBD2Dashboard from ui.<module_name>, falling back to <module_name>."""
    for candidate in (f"ui.{module_name}", module_name):
        try:
            mod = importlib.import_module(candidate)
            return getattr(mod, "OBD2Dashboard")
        except (ImportError, AttributeError):
            continue
    raise ImportError(
        f"Could not find OBD2Dashboard in 'ui.{module_name}' or '{module_name}'."
    )


def select_theme():
    """Launch the color-coded theme selector UI before OBD initialization."""
    selector_root = tk.Tk()
    # Color-coded theme registry (module_name under ui/ with root-level fallback)
    with open("themes.json") as f:
        selector = ThemeSelectorUI(selector_root, json.load(f))

    selector_root.mainloop()
    return selector.selected_module


class OBDDataReader:

    def bridge_socket_to_pty(self, sock: socket.socket, master_fd: int, stop_event: threading.Event):
        sock.setblocking(False)
        os.set_blocking(master_fd, False)

        while not stop_event.is_set():
            rlist, _, _ = select.select([sock.fileno(), master_fd], [], [], 0.1)

            if sock.fileno() in rlist:
                try:
                    data = sock.recv(1024)
                    if not data:
                        break
                    os.write(master_fd, data)
                except BlockingIOError:
                    pass
                except OSError:
                    break

            if master_fd in rlist:
                try:
                    data = os.read(master_fd, 1024)
                    if not data:
                        break
                    sock.sendall(data)
                except BlockingIOError:
                    pass
                except OSError:
                    break

    def __init__(self, callback):
        """Initialize OBD reader with a callback for data sharing"""
        self.callback = callback
        self.connection = None
        self.running = False
        self.current_value = {}
        self.obd_delay = 0.075
        self.start_time = time.time()
        # Load commands from JSON
        with open("run_sequence.json", "r") as file:
            commands_file = json.load(file)
            self.all_commands = [obd.commands[key] for key in commands_file]

    def watch_commands(self):
        self.connection.stop()
        for cmd in self.all_commands:
            self.connection.watch(cmd)

    def connect(self):
        try:
            stop_event = threading.Event()
            master_fd, slave_fd = pty.openpty()
            slave_name = os.ttyname(slave_fd)

            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            sock.settimeout(5.0)
            print(os.getenv("OBD_MAC_ID"), os.getenv("OBD_CANNEL_ID"))
            sock.connect((os.getenv("OBD_MAC_ID"), int(os.getenv("OBD_CANNEL_ID"))))
            bridge_thread = threading.Thread(
                target=self.bridge_socket_to_pty,
                args=(sock, master_fd, stop_event),
                daemon=True,
            )
            bridge_thread.start()

            # Give the bridge a moment before OBD initialization probes AT commands
            time.sleep(0.2)
            self.connection = obd.OBD(slave_name, fast=False, timeout=5.0)
            """Establish connection to OBD interface"""
            if self.connection.is_connected():
                print(f"Connected to: {self.connection.port_name()}")
                response = self.connection.query(obd.commands["ELM_VERSION"])
                if not response.is_null() and response.value is not None:
                    self.current_value["ELM_VERSION"] = {
                        "value": str(response.value),
                        "unit": str(response.value.units) if hasattr(response.value, 'units') else "N/A"
                    }
                    print("ELM VERSION : ", self.current_value["ELM_VERSION"]["value"])

                self.connection.close()

                self.connection = Async(slave_name, fast=False, timeout=5.0, delay_cmds=self.obd_delay)
                if self.connection.is_connected():
                    print(f"Async Connection established with: {self.connection.port_name()}")
                    return True
                else:
                    print("Failed to Async Connect to OBD2 interface!")
                    return False
            else:
                print("Failed to connect to OBD2 interface!")
                return False
        except Exception as e:
            traceback.print_exc()
            print(f"Connection error: {e}")
            return False

    def fetch_data(self):
        """Fetch sensor data and put it in the callback"""

        time_delta = round(float(time.time() - self.start_time), 1)
        self.current_value["RUN_TIME"] = {
            "value": f"{time_delta} second",
            "unit": "second"
        }

        for cmd in self.all_commands:
            try:
                response = self.connection.query(cmd)
                if not response.is_null() and response.value is not None:
                    self.current_value[cmd.name]= {
                        "value": str(response.value),
                        "unit": str(response.value.units) if hasattr(response.value, 'units') else "N/A"
                    }
                    self.callback(self.current_value)
            except Exception as e:
                print("ERROR fetching sensor data ",e)
                pass  # Silently skip errors for individual sensors


    def run(self):
        """Main loop for reading OBD data"""
        # Watch all commands
        self.watch_commands()

        self.connection.start()

        self.running = True
        while self.running:
            try:
                self.fetch_data()
            except Exception as e:
                print(f"Error reading data: {e}")
                time.sleep(1)

    def stop(self):
        """Stop the reading loop and close connection"""
        self.running = False
        if self.connection and self.connection.is_connected():
            self.connection.close()
            print("OBD connection closed")


class IntegratedDashboard:
    def __init__(self, dashboard_cls):
        """Initialize the integrated dashboard with the selected theme class."""
        self.root = tk.Tk()
        self.reader_thread = None
        self.root.title("OBD-II")
        self.root.configure(bg="#06080d")
        self.root.geometry("480x320")
        self.root.minsize(480, 320)

        self.dashboard_cls = dashboard_cls
        self.dashboard = dashboard_cls(self.root)
        self.reader = OBDDataReader(self.dashboard.enqueue_data)

        # Bind window close event
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    def _show_loading_screen(self):
        """Render a static loading screen before blocking on OBD connect."""
        loading_frame = tk.Frame(self.root, bg="#06080d")
        loading_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            loading_frame,
            text="CONNECTING TO OBD-II...",
            fg="#38bdf8",
            bg="#06080d",
            font=("DejaVu Sans", 14, "bold"),
        ).place(relx=0.5, rely=0.45, anchor="center")

        tk.Label(
            loading_frame,
            text="Initializing Bluetooth & ECU link",
            fg="#94a3b8",
            bg="#06080d",
            font=("DejaVu Sans", 9),
        ).place(relx=0.5, rely=0.58, anchor="center")

        self.root.update()  # Paint immediately before connect() blocks
        return loading_frame

    def start_reader_thread(self):
        """Start the OBD reader in a separate thread"""
        self.reader_thread = threading.Thread(target=self.reader.run, daemon=True)
        self.reader_thread.start()
        print("OBD reader thread started")

    def on_closing(self):
        """Handle window close event"""
        print("Shutting down...")
        self.reader.stop()
        if self.reader_thread:
            self.reader_thread.join(timeout=2)
        self.root.destroy()

    def run(self):
        """Start the application"""
        print("Starting OBD Dashboard...")
        loading_frame = self._show_loading_screen()

        # Connect to OBD
        if self.reader.connect():
            loading_frame.destroy()
            # Start reader thread
            self.start_reader_thread()

            # Start Tkinter main loop
            self.root.update_idletasks()  # Force window to fully render
            self.root.mainloop()
        else:
            print("Failed to connect to OBD interface. Exiting...")
            self.root.destroy()

if __name__ == "__main__":
    selected_module = select_theme()
    if not selected_module:
        print("No theme selected. Exiting...")
    else:
        dashboard_cls = load_dashboard_class(selected_module)
        app = IntegratedDashboard(dashboard_cls)
        app.run()