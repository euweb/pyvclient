import logging
import re

from pyvclient.utils.repeating_timer import RepeatingTimer
from pyvclient.ha.ha_viessmann_device import ViessmannDevice

logger = logging.getLogger(__name__)

rx_dict = {
    'type': re.compile(r'Type:(?P<type>.*)'),
    'enum_value': re.compile(r'Enum Bytes: (?P<value>\d+) Text: (?P<text>.*)'),
    'unit': re.compile(r'Einheit:\s*(?P<unit>.*)'),
    'calc': re.compile(r'Get-Calc: (?P<calc>.*)')
}


class ObjectView(object):

    def __init__(self, d):
        self.__dict__ = d


class UpdateCallback:
    """Callback for periodic property updates."""

    def __init__(self, device):
        self.properties = []
        self.device = device

    def __call__(self):
        self.device.update_properties(self.properties)

    def add_property(self, command):
        self.properties.append(command)


def _parse_line(line):
    for key, rx in rx_dict.items():
        match = rx.search(line)
        if match:
            return key, match
        # if there are no matches
    return None, None


class PyVClient:

    def __init__(self, vcomm, config):
        self.vcomm = vcomm
        self.config = ObjectView(config)
        self.properties = self.config.Properties
        self.precision = self.config.Precision

        # Retry connecting to vcontrold for up to 60 seconds at startup.
        # This avoids publishing wrong MQTT discovery configs (type=short/unit=celsius)
        # from stub items when vcontrold is not yet ready after a system reboot.
        import time as _time
        self.items = None
        max_retries = 12
        retry_delay = 5  # seconds
        for attempt in range(1, max_retries + 1):
            try:
                self.items = self._get_items()
                logger.info(f"vcontrold connection successful on attempt {attempt}")
                break
            except Exception as e:
                if attempt < max_retries:
                    logger.warning(
                        f"vcontrold not ready (attempt {attempt}/{max_retries}): {e} "
                        f"-- retrying in {retry_delay}s"
                    )
                    _time.sleep(retry_delay)
                else:
                    logger.error(
                        f"vcontrold still not available after {max_retries} attempts: {e}. "
                        "Starting without items -- discovery will be deferred until first poll."
                    )

        if self.items is None:
            # Do NOT use _create_stub_items() here: stubs default to type=short which
            # causes wrong MQTT discovery messages (unit=Celsius for counters/hours).
            # Start with an empty set; vcontrold will be retried on the next poll cycle.
            logger.warning("Starting with empty item set. MQTT discovery deferred.")
            self.items = {}

        self.device = ViessmannDevice(
            list(self.items.values()),
            vcomm=vcomm,
            mqtt_settings=self.config.MQTT_SETTINGS
        )
        self.device.start()

    def _create_stub_items(self):
        """Create stub items when vcontrold is not available."""
        items = {}
        for cmd in self.properties:
            prop_cfg = self.properties[cmd]
            data = ObjectView({
                'name': cmd,
                'get_command': 'get' + cmd,
                'settable': not prop_cfg['readonly'],
                'type': 'short',  # Default type
                'unit': '',
                'value': 0,
                'raw_value': '0',
                'config': prop_cfg,
            })
            items[cmd] = data
        return items

    def _get_items(self):
        items = []
        detail_commands = {cmd: 'detail get' + cmd for cmd in self.properties}
        details = self.vcomm.process_commands(detail_commands.values())

        commands = {cmd: 'get' + cmd for cmd in self.properties}
        values = self.vcomm.process_commands(commands.values())

        for cmd in self.properties:
            detail = details.get(detail_commands[cmd])
            lines = values.get(commands[cmd]) or ['']
            raw_value = '\n'.join(lines) if self.properties[cmd].get('entity_type') == 'schedule' else lines[0]
            if raw_value.startswith('ERR:') or any(l.startswith('ERR:') for l in detail):
                logger.warning("Skipping property %s: vcontrold reports '%s'", cmd, raw_value)
                continue
            items.append(self.parse_item(cmd,
                                         self.properties.get(cmd),
                                         detail,
                                         raw_value))

        return {item.name: item for item in items}

    def update_properties(self, properties):
        logger.debug(properties)
        commands = {cmd: 'get' + cmd for cmd in properties}
        values = self.vcomm.process_commands(commands.values())
        for prop in properties:
            value_raw = values.get(commands[prop])
            self.device.update_value(
                prop,
                self.parse_value(value_raw[0], self.items.get(prop)))

    def setup_timers(self):
        """Setup periodic update timers for properties."""
        logger.info("Setting up periodic update timers")
        callbacks = {}
        for prop in self.properties:
            interval = self.properties[prop]['interval']
            if interval not in callbacks:
                callbacks[interval] = UpdateCallback(self.device)
            callbacks[interval].add_property(prop)

        for interval, callback in callbacks.items():
            repeating_timer = RepeatingTimer(interval)
            repeating_timer.add_callback(callback)

        logger.info(f"Setup {len(callbacks)} timers")

    def parse_value(self, value, item):
        value = str(value).replace(item.unit, '').strip()
        if item.type == 'short':
            digits = self.precision.get(item.calc)
            logger.debug("Precision: %s", digits)
            if digits:
                value = round(float(value), digits)
            else:
                value = float(value)
        elif item.type == 'int' or item.type == 'uint':
            value = int(float(value))
        return value

    def parse_item(self, command, props, detail, raw_value):
        get_command = 'get' + command

        data = {
            'name': command,
            'get_command': get_command,
            'settable': not props['readonly'] or False,
            'config': props,
            'type': '',
            'unit': '',
            'calc': None,
        }

        for line in detail:
            key, match = _parse_line(line)

            if key == 'type':
                data[key] = (match.group('type').strip())

            if key == 'unit':
                data[key] = (match.group('unit').strip())

            if key == 'enum_value':
                if 'enum' in data:
                    data['enum'].append(match.group('text').strip())
                else:
                    data['enum'] = [match.group('text').strip()]
            if key == 'calc':
                data['calc'] = (match.group('calc').strip())

        data = ObjectView(data)

        data.raw_value = raw_value
        data.value = self.parse_value(raw_value, data)

        return data
