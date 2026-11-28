import logging
import socket
import threading
import time

logger = logging.getLogger(__name__)


class SimpleTelnet:
    """Simple telnet replacement for basic operations."""
    
    def __init__(self, host, port, timeout=10):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect((host, port))
        
    def read_until(self, expected, timeout=10):
        """Read until expected bytes are found."""
        self.sock.settimeout(timeout)
        buf = b''
        while expected not in buf:
            try:
                data = self.sock.recv(1024)
                if not data:
                    break
                buf += data
            except socket.timeout:
                break
        return buf
    
    def write(self, data):
        """Write data to socket."""
        self.sock.sendall(data)
    
    def get_socket(self):
        """Get underlying socket."""
        return self.sock
    
    def close(self):
        """Close connection."""
        try:
            self.sock.close()
        except:
            pass


class VCommError(Exception):
    pass


class VComm():
    _has_lock = False

    def __init__(self, host='127.0.0.1', port=3002):
        self.host = host
        self.port = port
        self._lock = threading.Lock()
        self._connection_errorlog = 5
        self._connection_attempts = 0
        self._has_lock = False
        self.connected = False
        self.tn = None  # Initialize to None

    def __connect(self):
        logger.info("connect to vcontrold")
        if self.__connected():
            return
        try:
            logger.debug('create new connection to %s',
                              self.host)
            self.tn = SimpleTelnet(self.host, self.port)
            prompt = self.tn.read_until(b"vctrld>")
            if b"vctrld>" not in prompt:
                raise VCommError(
                    f"No prompt from vcontrold at {self.host}:{self.port}"
                )
            logger.debug("Connected successfully to %s", self.host)
        except Exception as e:
            logger.error("Connection setup failed for %s:%s: %s", self.host, self.port, e)
            try:
                if self.tn is not None:
                    self.tn.close()
            except Exception:
                pass
            self.tn = None
            self.connected = False
        else:
            self.connected = True

    
    def __connected(self):
        # see: https://stackoverflow.com/questions/8480766/detect-a-closed-connection-in-pythons-telnetlib/42124099
        try:
            if self.tn is None:
                return False
            if self.tn.get_socket().fileno() == -1:
                return False
            else:
                return True
        except AttributeError:
            logger.debug("tn object doesn't exist - not yet connected")
            return False

    def __close(self):
        logger.info("disconnect from vcontrold")
        try:
            if self.tn is not None:
                self.tn.write(b"quit\n")
                self.tn.close()
        except Exception as e:
            logger.error(e)
        finally:
            self.tn = None
            self.connected = False
            # TODO fix hack due to reconnection errors
            time.sleep(1)
    
    def __cleanup(self):
        if self._has_lock:
            if self.connected:
                self.__close()
            self._lock.release()
            self._has_lock = False

    def __request(self, cmd):

        logger.debug("command: %s", cmd)

        attempts = 3  # Reduced from 5 to fail faster

        value = None

        while not value:

            if not self.__connected():
                self.__connect()
            
            if not self.connected:
                attempts -= 1
                if attempts < 0:
                    self.__cleanup()
                    raise VCommError(f"No connection to vcontrold at {self.host}:{self.port}")
                time.sleep(1)
                continue

            try:
                self.tn.write(cmd.encode('utf-8') + b"\n")
                value = self.tn.read_until(
                    b'vctrld>'
                ).decode('utf-8').splitlines()[:-1]
                logger.debug("received value: " + str(value))
                if value and value[0] == 'ERR: <RECV: read error 11':
                    logger.error('viessmann: received error for %s', cmd)
                    value = None
            except Exception as e:
                logger.error(e)
                self.connected = False
                try:
                    if self.tn is not None:
                        self.tn.close()
                except Exception:
                    pass
                self.tn = None
                attempts -= 1
                if attempts < 0:
                    self.__cleanup()
                    raise VCommError(f"No connection to vcontrold at {self.host}:{self.port}")
                time.sleep(1)

        return value

    def set_command(self, reg, value):
        logger.debug("set  %s to %s", reg, value)
        self._lock.acquire()
        self._has_lock = True

        attempt = 5
        success = False

        cmd = 'set' + reg + " " + value + "\n"

        if not self.__connected():
            self.__connect()

        while ((not success) & (attempt > 0)):
            try:
                logger.debug("set: [" + cmd + "]")
                self.tn.write(cmd.encode('utf-8'))
                value = self.tn.read_until(b'vctrld>').decode('utf-8').splitlines()[:-1]
                logger.debug("received feedback: " + str(value))
                if str(value) == "['OK']":
                    success = True
                attempt -= 1
            except Exception as e:
                logger.error(e)
                attempt -= 1
                if attempt < 0:
                    self.__cleanup()
                    raise VCommError("No connection to vcontrold possible")
                        
        self.__cleanup()
        return success

    def process_commands(self, commands):
        logger.info("process commands")
        logger.debug(commands)
        self._lock.acquire()
        self._has_lock = True
        ret = {}
        try:
            for cmd in commands:
                ret.update({cmd: self.__request(cmd)})
        finally:
            self.__cleanup()

        return ret

    def process_command(self, cmd):
        return self.process_commands([cmd])

    def get_commands(self):
        return self.process_command('commands')

    def get_device(self):
        return self.process_command('device')
