import json
import time
import obd


def serialize_value(val):
    """Convert python-obd response values (including Pint quantities) into JSON-safe types."""
    if val is None:
        return None
    # Pint Quantity objects have .magnitude and .units
    if hasattr(val, "magnitude") and hasattr(val, "units"):
        return {
            "value": float(val.magnitude) if isinstance(val.magnitude, (int, float)) else str(val.magnitude),
            "unit": str(val.units),
        }
    if isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, (list, tuple)):
        return [serialize_value(item) for item in val]
    if isinstance(val, dict):
        return {str(k): serialize_value(v) for k, v in val.items()}
    # Fallback for custom objects (e.g., BitArray, Status, Monitor tests)
    return str(val)


def capture_sensors(connection):
    """Query all supported commands and return a JSON-ready dictionary."""
    snapshot = {
        "timestamp": time.time(),
        "status": connection.status(),
        "sensors": {},
    }

    for cmd in sorted(connection.supported_commands, key=lambda c: c.name):
        # Skip PID-bitmap discovery commands if you only want sensor/diagnostic values
        if cmd.name.startswith("PIDS_"):
            continue

        response = connection.query(cmd)
        if response.is_null():
            snapshot["sensors"][cmd.name] = None
        else:
            snapshot["sensors"][cmd.name] = serialize_value(response.value)

    return snapshot


def main():
    # Pass a port string like "/dev/ttyUSB0" or "COM3" if auto-connect doesn't find your adapter
    connection = obd.OBD()

    if not connection.is_connected():
        print(json.dumps({"error": "Failed to connect to OBD-II adapter"}, indent=2))
        return

    try:
        data = capture_sensors(connection)
        print(json.dumps(data, indent=2))
    finally:
        connection.close()


if __name__ == "__main__":
    main()