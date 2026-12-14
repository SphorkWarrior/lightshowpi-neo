#!/usr/bin/env python
#
# Licensed under the BSD license.  See full license in LICENSE file.
# http://www.lightshowpi.org/
#
# Author: Ryan Jennings
# Author: Chris Usey
# Author: Todd Giles (todd@lightshowpi.org)
# Author: Tom Enos (tomslick.ca@gmail.com)

"""Control the Raspberry pi hardware.

The hardware controller handles all interaction with the raspberry pi
hardware to turn the lights on and off.

Third party dependencies:

lgpio: modern GPIO library for Linux (via gpio_adapter.py)
    https://pypi.org/project/lgpio/
"""

import argparse
import json
import logging
import math
import time
import sys
import Platform
import random
import atexit
import signal
import threading
import os
import numpy as np
from multiprocessing.managers import BaseManager

from collections import defaultdict

import configuration_manager
import networking
import networking_sacn

# LED module is optional (only needed for RGB LED strips/matrices)
try:
    import led_module
    LED_MODULE_AVAILABLE = True
except ImportError as e:
    logging.warning(f"LED module not available: {e}. RGB LED features will be disabled.")
    LED_MODULE_AVAILABLE = False
    led_module = None

args = None
cm = None


def exit_function():
    """atexit function"""
    if args:
        if not args.state == "on" and not args.state == "off":
            hc.turn_off_lights()
        if args.state == "random_pattern":
            exit_event.set()
            time.sleep(3)
            hc.turn_off_lights()


atexit.register(exit_function)

# Remove traceback on Ctrl-C
#signal.signal(signal.SIGINT, lambda x, y: sys.exit(0))
signal.signal(signal.SIGINT, signal.SIG_IGN)

# Test if running on a RaspberryPi
is_a_raspberryPI = Platform.platform_detect() == 1

if is_a_raspberryPI:
    # Use modern lgpio-based adapter on Raspberry Pi
    import gpio_adapter as wiringpi
else:
    # Use mock for testing on non-Pi systems
    import wiring_pi as wiringpi

    logging.debug("Not running on a raspberryPI")

class LEDManager(BaseManager):
    pass

class Hardware(object):

    def __init__(self, param_config=None):
        self.cm = configuration_manager.Configuration(param_config=param_config)
        global cm
        cm = self.cm

        # list to store the Channels instances in
        self.channels = list()

        # network setup if used
        self.network = networking.Networking(cm)
        self.server = self.network.networking == "server" or self.network.networking == "serverjson"
        self.broadcast = self.network.broadcast

        self.led = None
        if self.cm.configs.led:
            if not LED_MODULE_AVAILABLE:
                logging.warning("LED configuration found but led_module is not available. "
                              "Install BiblioPixel to enable RGB LED support.")
            else:
                self.led = list()
                if self.cm.configs.led_multiprocess:
                    LEDManager.register('LED', led_module.Led)
                    for lc in self.cm.configs.led:
                        self.cm.set_led(config_file=lc)
                        self.ledmanager = LEDManager()
                        self.ledmanager.start()
                        self.cm.led.multiprocess = True
                        self.led.append(self.ledmanager.LED(self.cm.led))
                else:
                    for lc in self.cm.configs.led:
                        self.cm.set_led(config_file=lc)
                        self.cm.led.multiprocess = False
                        self.led.append(led_module.Led(self.cm.led))

        self.create_lights()
        self.set_overrides()

    # Methods
    @staticmethod
    def enable_device():
        """enable the specified device """
        try:
            devices = cm.hardware.devices

            for key in devices.keys():
                device = key
                device_slaves = devices[key]

                if device.lower() == "mcp23008":
                    for slave in device_slaves:
                        params = slave
                        wiringpi.mcp23008SetupPY(int(params['pinBase']),
                                               int(params['i2cAddress'],
                                                   16))

                elif device.lower() == "mcp23s08":
                    for slave in device_slaves:
                        params = slave
                        wiringpi.mcp23s08SetupPY(int(params['pinBase']),
                                               int(params['spiPort'],
                                                   16),
                                               int(params['devId']))

                elif device.lower() == "mcp23016":
                    for slave in device_slaves:
                        params = slave
                        wiringpi.mcp23016SetupPY(int(params['pinBase']),
                                               int(params['i2cAddress'],
                                                   16))

                elif device.lower() == "mcp23017":
                    for slave in device_slaves:
                        params = slave
                        wiringpi.mcp23017SetupPY(int(params['pinBase']),
                                               int(params['i2cAddress'],
                                                   16))

                elif device.lower() == "mcp23s17":
                    for slave in device_slaves:
                        params = slave
                        wiringpi.mcp23s17SetupPY(int(params['pinBase']),
                                               int(params['spiPort'],
                                                   16),
                                               int(params['devId']))

                elif device.lower() == "sr595":
                    for slave in device_slaves:
                        params = slave
                        wiringpi.sr595SetupPY(int(params['pinBase']),
                                            int(params['numPins']),
                                            int(params['dataPin']),
                                            int(params['clockPin']),
                                            int(params['latchPin']))

                elif device.lower() == "pcf8574":
                    for slave in device_slaves:
                        params = slave
                        wiringpi.pcf8574SetupPY(int(params['pinBase']),
                                              int(params['i2cAddress'],
                                                  16))

                else:
                    logging.error("Device defined is not supported, please check "
                                  "your devices settings: " + str(device))
        except Exception as error:
            logging.debug("Error setting up devices, please check your devices "
                          "settings.")
            logging.debug(error)

    def create_lights(self):
        """
        Create a Channel instance for each gpio pin to be used,
        setting up
        """
        for channel in range(cm.hardware.gpio_len):
            self.channels.append(Channel(cm.hardware.gpio_pins[channel],
                                         cm.hardware.is_pin_pwm[channel],
                                         cm.hardware.active_low_mode[channel],
                                         cm.hardware.pwm_range,
                                         cm.hardware.piglow))

    def set_overrides(self):
        """
        Set override flags if they are to be used
        """
        for channel in range(cm.hardware.gpio_len):
            self.channels[channel].set_always_off(
                channel + 1 in cm.lightshow.always_off_channels)
            self.channels[channel].set_always_on(
                channel + 1 in cm.lightshow.always_on_channels)
            self.channels[channel].set_inverted(
                channel + 1 in cm.lightshow.invert_channels)

    def set_pins_as_outputs(self):
        """Set all the configured pins as outputs."""
        for pin in range(cm.hardware.gpio_len):
            self.set_pin_as_output(pin)

    def set_pins_as_inputs(self):
        """Set all the configured pins as inputs."""
        for pin in range(cm.hardware.gpio_len):
            self.set_pin_as_input(pin)

    def set_pin_as_output(self, pin):
        """
        Set the specified pin as an output.

        :param pin: int, index of pin in gpio_pins
        """
        self.channels[pin].set_as_output()

    def set_pin_as_input(self, pin):
        """
        Set the specified pin as an input.

        :param pin: int, index of pin in gpio_pins
        """
        self.channels[pin].set_as_input()

    def turn_on_lights(self, use_always_onoff=False):
        """
        Turn on all the lights

        But leave off all lights designated to be always off if specified.

        :param use_always_onoff: int or boolean, should always on/off be used
        """
        for pin in range(cm.hardware.physical_gpio_len):
            self.set_light(pin, use_always_onoff, 1.0)

        if self.led:
            for led_instance in self.led:
                led_instance.all_set_on = True
                led_instance.all_leds_on()

    def turn_off_lights(self, use_always_onoff=False):
        """
        Turn off all the lights

        But leave on all lights designated to be always on if specified.

        :param use_always_onoff: int or boolean, should always on/off be used
        """
        for pin in range(cm.hardware.physical_gpio_len):
            self.set_light(pin, use_always_onoff, 0)

        if self.led:
            for led_instance in self.led:
                led_instance.all_set_on = False
                led_instance.all_leds_off()

    # turn_off_light and turn_on_light are left in for compatibility
    # with external scripts and will be removed in future versions
    def turn_off_light(self, pin, use_overrides=False):
        """
        Turn off the specified light

        Taking into account various overrides if specified.

        :param pin: index of pin in cm.hardware.gpio_pins
        :type pin: int

        :param use_overrides: should overrides be used
        :type use_overrides: bool
        """
        self.set_light(pin, use_overrides, 0)

    def turn_on_light(self, pin, use_overrides=False, brightness=1.0):
        """
        Turn off the specified light

        Taking into account various overrides if specified.

        :param pin: index of pin in cm.hardware.gpio_pins
        :type pin: int

        :param use_overrides: should overrides be used
        :type use_overrides: bool
        """
        self.set_light(pin, use_overrides, brightness)

    def set_light(self, pin, use_overrides=False, brightness=1.0):
        """Set the brightness of the specified light

        Taking into account various overrides if specified.
        The default is full on (1.0)
        To turn a light off pass 0 for brightness
        If brightness is a float between 0 and 1.0 that level
        will be set.

        This function replaces turn_on_light and turn_off_light

        :param pin: index of pin in cm.hardware.gpio_pins
        :type pin: int

        :param use_overrides: should overrides be used
        :type use_overrides: bool

        :param brightness: float, a float representing the brightness of the lights
        :type brightness: float
        """
        #if not self.network.playing and self.server:
        if self.server:
            data = networking.BcastPin(pin=cm.hardware.gpio_pins.index(cm.hardware.gpio_pins[pin]),brightness=brightness,use_overrides=use_overrides)
            self.broadcast(data)

        self.channels[pin].set_action(use_overrides, brightness)

    def set_array(self, brightnesses, use_overrides=False):
        """Set the brightness of all lights based on an array

        Taking into account various overrides if specified.
        The default is full on (1.0)
        To turn a light off pass 0 for brightness
        If brightness is a float between 0 and 1.0 that level
        will be set.

        :param use_overrides: should overrides be used
        :type use_overrides: bool

        :param brightness: float, a float representing the brightness of the lights
        :type brightness: float
        """

        #if not self.network.playing and self.server:
        if self.server:
            data = networking.BcastArray(array=brightnesses,use_overrides=use_overrides)
            self.broadcast(data)

        if len(brightnesses) != cm.hardware.physical_gpio_len:
            logging.warning("brightnesses length {} not equal to physical_gpio_length {}", len(brightnesses), cm.hardware.physical_gpio_len)
        for pin in range(min(len(brightnesses),cm.hardware.physical_gpio_len)):
            self.channels[pin].set_action(use_overrides, brightnesses[pin])

    def set_custom_overrides(self, always_off=[], always_on=[], inverted=[]):
        """Adds ability to set custom overrides directly

        :param always_off: list of always_off pins. An empty list means do nothing
        :type always_off: list

        :param always_on: list of always_off pins. -1 means no always_on pins. An empty list means do nothing
        :type always_on: list

        :param inverted: list of inverted pins. -1 means invert nothing. An empty list means do nothing
        :type inverted: list

        """

        self.set_overrides()
        if self.server:
            # Check if using sACN with control plane
            if hasattr(self.network, 'broadcast_overrides'):
                # sACN mode - use control plane (JSON over UDP)
                self.network.broadcast_overrides(always_off=always_off, always_on=always_on, inverted=inverted)
                logging.info(f"Sent overrides via sACN control plane")
            else:
                # Legacy mode - use pickle broadcast
                data = networking.BcastOverrides(always_off=always_off,always_on=always_on,inverted=inverted)
                self.broadcast(data)
        else:
            if self.network.get_overrides:
                for channel in range(cm.hardware.gpio_len):
                    if always_off:
                        self.channels[channel].set_always_off(
                            channel + 1 in always_off)
                    if always_on:
                        self.channels[channel].set_always_on(
                            channel + 1 in always_on)
                    if inverted:
                        self.channels[channel].inverted(
                            channel + 1 in inverted)

    def receive_and_process(self):
        channels = self.network.channels

        # Check for control messages first (sACN control plane)
        if hasattr(self.network, 'receive_control_message'):
            ctrl_msg = self.network.receive_control_message()
            if ctrl_msg:
                # Handle different control message types
                if ctrl_msg.get('type') == 'overrides':
                    # Apply override configuration
                    self.set_custom_overrides(
                        always_off=ctrl_msg.get('always_off', []),
                        always_on=ctrl_msg.get('always_on', []),
                        inverted=ctrl_msg.get('inverted', [])
                    )
                    logging.info(f"Received overrides via sACN control plane")

        # Receive data (sACN or legacy)
        data = self.network.receive()
        temp_override = True

        if self.led and isinstance(data[0], np.ndarray):
            for led_instance in hc.led:
                led_instance.write_all(data[0])

        if isinstance(data[0], int):
            pin = data[0]
            for x in range(len(channels)):
                if pin == abs(channels[x]):
                    # Generally these are not music related, so let's ignore the overrides
                    self.set_light(x, False, float(data[1] if channels[pin] >= 0 else 0))
            return

        elif isinstance(data[0], np.ndarray):
            brightness_levels = data[0]

        elif isinstance(data[0], networking.BcastPin):
            pin = data[0].pin
            for x in range(len(channels)):
                if pin == abs(channels[x]):
                    self.set_light(x, data[0].use_overrides, float(data[0].brightness if channels[pin] >= 0 else 0))
            return

        elif isinstance(data[0], networking.BcastOverrides):
            self.set_custom_overrides(always_off=data[0].always_off, always_on=data[0].always_on, inverted=data[0].inverted)
            return

        elif isinstance(data[0], networking.BcastArray):
            brightness_levels = data[0].array
            temp_override = data[0].use_overrides

        else:
            logging.warning("unrecognized type of received net data[0] {}", type(data[0]))
            return

        for pin in range(len(channels)):
            self.set_light(pin, temp_override, brightness_levels[channels[pin]] if channels[pin] >= 0 else 0)


    def clean_up(self):
        """
        Clean up and end the lightshow

        Turn off all lights and set the pins as inputs
        """
        self.network.unset_playing()
        self.turn_off_lights()
        self.network.close_connection()
        self.set_pins_as_inputs()

    def initialize(self,reset=True):
        """Set pins as outputs and start all lights in the off state."""
        wiringpi.wiringPiSetupPY()
        self.enable_device()
        self.set_pins_as_outputs()
        if reset:
            self.turn_off_lights()


class Channel(object):
    """
    Channel class
    """

    def __init__(self, pin_number, pin_mode, active_low_mode, pwm_max, piglow=False):
        self.pin_number = pin_number
        self.pwm = pin_mode

        self.pwm_max = pwm_max
        self.active_low_mode = active_low_mode

        self.pwm_on = pwm_max * int(not active_low_mode)
        self.pwm_off = pwm_max * int(active_low_mode)

        self.inout = 'Not set'
        self.always_on = False
        self.always_off = False
        self.inverted = False

        if self.pwm:
            self.action = lambda b: wiringpi.softPwmWritePY(self.pin_number,
                                                          int(b * self.pwm_max))
        elif piglow:
            self.action = lambda b: wiringpi.analogWritePY(self.pin_number + 577, int(b * 255))
        else:
            self.action = lambda b: wiringpi.digitalWritePY(self.pin_number, int(b > 0.5))

    def set_as_input(self):
        """
        set up this pin as input
        """
        self.inout = 'pin is input'
        wiringpi.pinModePY(self.pin_number, 0)

    def set_as_output(self):
        """
        set up this pin as output
        """
        self.inout = 'pin is output'
        if self.pwm:
            wiringpi.softPwmCreatePY(self.pin_number, 0, self.pwm_max)
        else:
            wiringpi.pinModePY(self.pin_number, 1)

    def set_always_on(self, value):
        """
        Should this channel be always on

        :param value: boolean
        """
        self.always_on = value

    def set_always_off(self, value):
        """
        Should this channel be always off

        :param value: boolean
        """
        self.always_off = value

    def set_inverted(self, value):
        """
        Should this channel be inverted

        :param value: boolean
        """
        self.inverted = value

    def set_action(self, use_overrides=False, brightness=1.0):
        """
        Turn this light on or off, or some value in-between

        Taking into account various overrides if specified.
        :param use_overrides: int or boolean, should overrides be used
        :param brightness: float, between 0.0 and 1.0, brightness of light
        0.0 is full off
        1.0 is full on

        """
        if self.active_low_mode:
            brightness = 1.0 - brightness

        if use_overrides:
            if self.always_off:
                brightness = 0
            elif self.always_on:
                brightness = 1

            if self.inverted:
                brightness = 1 - brightness

        self.action(brightness)


# test functions
def light_on(pins, override=False, brightness=1.0):
    """work around to make custom channel mapping work with hardware tests"""
    if ccm:
        pins = ccm_map[pins]
    else:
        pins = [pins]

    if len(pins) == 0:
        return

    for pin in pins:
        if not cm.hardware.is_pin_pwm[pin]:
            brightness = 1

        hc.set_light(pin, use_overrides=override, brightness=brightness)


def light_off(pins, override=False, brightness=0.0):
    """work around to make custom channel mapping work with hardware tests"""
    if ccm:
        pins = ccm_map[pins]
    else:
        pins = [pins]

    if len(pins) == 0:
        return

    for pin in pins:
        hc.set_light(pin, use_overrides=override, brightness=brightness)


def fade(from_test=False):
    """Fade lights in and out in sequence"""
    # Test fading in and out for each light configured in pwm mode
    if not from_test:
        print("Press <CTRL>-C to stop")

    if ccm:
        print("custom channel mapping is being used")
        print("multiple channels may display that the same time")

    while True:
        for light in lights:
            if ccm:
                for p in ccm_map[light]:
                    print("channel %s : gpio pin number %d" % (str(p + 1), cm.hardware.gpio_pins[p]))
            else:
                print("channel %s : gpio pin number %d" % (
                    str(light + 1), cm.hardware.gpio_pins[light]))

            print

            if cm.hardware.is_pin_pwm[light]:
                for _ in range(flashes):
                    for brightness in range(0, cm.hardware.pwm_range + 1):
                        # fade in
                        light_on(light, False, float(brightness) / cm.hardware.pwm_range)
                        time.sleep(sleep / cm.hardware.pwm_range)
                    for brightness in range(cm.hardware.pwm_range - 1, -1, -1):
                        # fade out
                        light_on(light, False, float(brightness) / cm.hardware.pwm_range)
                        time.sleep(sleep / cm.hardware.pwm_range)
            else:
                print("channel %s not set to pwm mode" % light)

        if from_test:
            return


def flash(from_test=False):
    """Flash lights in sequence"""
    if not from_test:
        print("Press <CTRL>-C to stop")

    if ccm:
        print("custom channel mapping is being used")
        print("multiple channels may display that the same time")

    while True:
        for light in lights:
            if ccm:
                for p in ccm_map[light]:
                    print("channel %s : gpio pin number %d" % (str(p + 1), cm.hardware.gpio_pins[p]))
            else:
                print("channel %s : gpio pin number %d" % (
                    str(light + 1), cm.hardware.gpio_pins[light]))

            print

            for _ in range(flashes):
                light_on(light, False, 1.0)
                time.sleep(sleep)
                light_off(light, False, 0.0)
                time.sleep(sleep)
        if from_test:
            return


def cylon():
    """Cylon

    Lights one channel at a time in order
    Then backs down to the first rapidly
    """
    # pause for 1 second
    time.sleep(1)

    # working loop
    print("Press <CTRL>-C to stop")
    while True:
        # here we just loop over the gpio pins and do something with them
        # except the last one
        for light in lights[:-1]:
            # turn off all the lights
            for l in lights:
                light_off(l, False, 0.0)

            # then turn on one
            light_on(light, False, 1.0)

            # wait a little bit
            time.sleep(.02)

        # to make the transition back smoother we handle the last pin here
        light_off(lights[-2], False, 0.0)
        light_on(lights[-1], False, 1.0)

        # this loop walks it back the other way
        for light in lights[::-1][:-1]:
            # turn off all the lights
            for l in lights:
                light_off(l, False, 0.0)

            # then turn on one
            light_on(light, False, 1.0)

            # wait a little bit
            time.sleep(.02)

        # again to make it smoother handle the first pin like the last pin
        light_off(lights[::-1][-2], False, 0.0)
        light_on(lights[::-1][-1], False, 1.0)


def random_pattern():
    """Display a random pattern of lights

    This will turn your lights on in a random pattern.  It will read the pin modes
    and use that for the channels you have set.  pwm fade for pwm mode and flash
    for onoff mode.

    From the command line you can set lights to work in groups by using the
    --lights_in_group option (default 1)
    --lights_in_group is the number of lights that you wish to be bound as a group.
    if set to 3, 3 channels will be bound to the first group, and this will continue
    until all channels have been use in order of pin assignment with the last
    group containing the all leftover channels in the case of odd assignment.

    and you can adjust the speed of fade with the --pwm_speed option (default .5).

    If you wish to alter the pattern delay the --sleep' (default 0.5 seconds) is
    the minimum between transitions and the maximum is defined as max_pause
    (default 4 time min_pause) in this function.  This value is a random time
    between the min and max values and not a guarantee of exact time between
    transitions and will change for every transitions.

    --pwm_speed is the time it takes for full on or full off measured in seconds.
    .5 is half a second and 1 is a full second

    A complete command string would look like
    sudo python hardware_controller --random_pattern --lights_in_group=2 --sleep=.75 --pwm_speed=1.5

    Initial implementation Thanks to Russell Pyburn.
    """
    # your gpio pins
    pins = cm.hardware.gpio_pins

    min_pause = sleep * 1000

    # min and max time to pause before restarting light group
    max_pause = min_pause * 4.0

    light_group = list()
    step_range = [_ for _ in range(cm.hardware.pwm_range)]
    step_range.extend([_ for _ in range(cm.hardware.pwm_range, -1, -1)])

    def the_lights(exit_e, lits):
        while True:
            if exit_e.is_set():
                break

            time.sleep(random.randrange(min_pause, max_pause) * .001)

            # activate the lights
            for stp in step_range:
                for pin in lits:
                    light_on(pins.index(pin), True, stp * .01)

                time.sleep(pwm_speed / float(cm.hardware.pwm_range))

    # start the threads
    for group in range(0, len(pins), lights_per_group):
        light_group.append(threading.Thread(target=the_lights, args=(
            exit_event, pins[group:group + lights_per_group],)))
        light_group[-1].setDaemon(True)
        light_group[-1].start()

    print("press <ctrl-c> to exit")
    while True:
        time.sleep(.1)


def dance():
    """
    dancing pair

    Start at each end and dance to the other using pwm or onoff
    """
    # the gpio pins in reversed order
    lights2 = lights[::-1]

    # get cm.hardware.pwm_range from the hc module
    # this is the max value for the pwm channels
    pwm_max = cm.hardware.pwm_range

    # working loop, we will do this sequence 10 times then end
    while True:
        # here we just loop over the gpio pins and turn them on and off
        # with the pwm feature of lightshowpi
        for light in range(int(len(lights) / 2)):
            if cm.hardware.is_pin_pwm[light]:
                for brightness in range(0, pwm_max):
                    # fade in
                    light_on(lights[light], False, float(brightness) / pwm_max)
                    light_on(lights2[light], False, float(brightness) / pwm_max)
                    time.sleep(.1 / pwm_max)

                for brightness in range(pwm_max - 1, -1, -1):
                    # fade out
                    light_on(lights[light], False, float(brightness) / pwm_max)
                    light_on(lights2[light], False, float(brightness) / pwm_max)
                    time.sleep(.1 / pwm_max)
            else:
                light_on(lights[light], False, 1.0)
                light_on(lights2[light], False, 1.0)
                time.sleep(.5)
                light_off(lights[light], False, 0.0)
                light_off(lights2[light], False, 0.0)

        for light in range(int(len(lights) / 2) - 1, -1, -1):
            if cm.hardware.is_pin_pwm[light]:
                for brightness in range(0, pwm_max):
                    # fade in
                    light_on(lights[light], False, float(brightness) / pwm_max)
                    light_on(lights2[light], False, float(brightness) / pwm_max)
                    time.sleep(.1 / pwm_max)

                for brightness in range(pwm_max - 1, -1, -1):
                    # fade out
                    light_on(lights[light], False, float(brightness) / pwm_max)
                    light_on(lights2[light], False, float(brightness) / pwm_max)
                    time.sleep(.1 / pwm_max)
            else:
                light_on(lights[light], False, 1.0)
                light_on(lights2[light], False, 1.0)
                time.sleep(.5)
                light_off(lights[light], False, 0.0)
                light_off(lights2[light], False, 0.0)


def step():
    """Test fading in and out for each light configured in pwm mode"""
    print("Press <CTRL>-C to stop")
    while True:
        for light in lights:
            print("channel %s " % light)
            for brightness in range(0, cm.hardware.pwm_range):
                # fade in
                light_on(light, False, float(brightness) / cm.hardware.pwm_range)
                time.sleep(sleep / cm.hardware.pwm_range)

        for light in reversed(lights):
            print("channel %s " % light)
            for brightness in range(cm.hardware.pwm_range - 1, -1, -1):
                # fade out
                if cm.hardware.is_pin_pwm[light]:
                    light_on(light, False, float(brightness) / cm.hardware.pwm_range)
                else:
                    light_off(light, False, 0)
                time.sleep(sleep / cm.hardware.pwm_range)


def test():
    pi_info = Platform.get_hardware_info()

    print("We are going to do some basic tests to make sure")
    print("your hardware is working as expected.")
    print("Raspberry Pi %s" % pi_info['model'])
    print("You have %s channels defined" % str(cm.hardware.gpio_len))
    print("They are using gpio pins %s" % ", ".join(map(str, cm.hardware.gpio_pins)))
    print("You have configured your relays as active %s" % (
        "low" if cm.hardware.active_low_mode else "high"))
    print("pin_modes are %s " % ", ".join(cm.hardware.pin_modes))
    print("custom_channel_mapping %s being used" % ("is" if ccm else "is not"))

    if ccm:
        print("[%s]" % ", ".join(map(str, cm.audio_processing.custom_channel_mapping)))

    print("\nFirst we are going to flash each light in order to see if they are all working")

    input("Press Enter to continue....")

    flash(True)

    print("If everything went correctly you should have seen each of your channels")
    print("flash one at a time in order of assignment.")

    while True:
        answer = input("Did you see all channels flash in order? (yes/no) ").lower()
        yes = ['yes', 'y', 'yep', 'ja', 'si', 'oui']
        no = ['no', 'n', 'nope', 'nein', 'non']

        if answer in yes or answer in no:
            if answer in yes:
                print("Great, your basic config is ready for you to start with\n\n")

                sys.exit(1)

            if answer in no:
                print("Lets make sure you're using the correct gpio pins")
                print("Here is what the %s header looks like\n" % pi_info['model'])
                print(Platform.get_gpio_header())
                print
                print("Make sure you are using the correct pins as listed above")

                if ccm:
                    print("Disable custom channel mapping to help with debugging your config")

                print("After you have made these corrections please rerun this test\n\n")

                sys.exit(1)

        print("Please answer yes or no")


# def main():
# """main"""
# hc.initialize()
# hc.network.unset_playing()
#
#     if args.test:
#         test()
#         return
#
#     if args.cleanup:
#         clean_up()
#
#     elif args.lights_off:
#         for light in lights:
#             light_off(light, False, 0.0)
#
#     elif args.lights_on:
#         for light in lights:
#             light_on(light, False, 1.0)
#
#     elif args.fade:
#         fade()
#
#     elif args.flash:
#         flash()
#
#     elif args.random_pattern:
#         random_pattern()
#
#     elif args.cylon:
#         cylon()
#
#     elif args.dance:
#         dance()
#
#     elif args.step:
#         step()
#
#     else:
#         parser.print_help()


def serve_test_mode(hc_instance):
    """Run a lightweight stdin/stdout JSON-line server for Web UI relay/hardware test mode."""
    gpio_len = cm.hardware.gpio_len
    levels = [0.0] * gpio_len
    try:
        hc_instance.initialize()
        hc_instance.turn_off_lights(False)

        ready_msg = {
            "ready": True,
            "channels": gpio_len,
            "pin_modes": list(cm.hardware.pin_modes),
        }
        sys.stdout.write(json.dumps(ready_msg) + "\n")
        sys.stdout.flush()

        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                cmd_obj = json.loads(line)
                cmd = cmd_obj.get("cmd")

                if cmd == "set":
                    idx = int(cmd_obj["channel"])
                    if idx < 0 or idx >= gpio_len:
                        raise ValueError(f"Channel {idx} out of range (0-{gpio_len - 1})")
                    state_on = bool(cmd_obj.get("state", False))
                    brightness = float(cmd_obj.get("brightness", 1.0)) if state_on else 0.0
                    brightness = max(0.0, min(1.0, brightness))
                    if state_on and brightness > 0.0:
                        hc_instance.set_light(idx, False, brightness)
                        levels[idx] = brightness
                    else:
                        hc_instance.set_light(idx, False, 0.0)
                        levels[idx] = 0.0
                    resp = {"ok": True, "levels": levels}

                elif cmd == "all":
                    on = bool(cmd_obj.get("on", False))
                    if on:
                        hc_instance.turn_on_lights(False)
                        levels = [1.0] * gpio_len
                    else:
                        hc_instance.turn_off_lights(False)
                        levels = [0.0] * gpio_len
                    resp = {"ok": True, "levels": levels}

                elif cmd == "pattern":
                    name = str(cmd_obj.get("name", "")).lower()
                    hc_instance.turn_off_lights(False)
                    if name == "flash":
                        for idx in range(gpio_len):
                            hc_instance.set_light(idx, False, 1.0)
                            time.sleep(0.25)
                            hc_instance.set_light(idx, False, 0.0)
                            time.sleep(0.08)
                    elif name == "step":
                        for idx in range(gpio_len):
                            hc_instance.set_light(idx, False, 1.0)
                            time.sleep(0.2)
                        time.sleep(0.25)
                        hc_instance.turn_off_lights(False)
                    elif name == "cylon":
                        seq = list(range(gpio_len)) + list(range(gpio_len - 2, -1, -1))
                        for idx in seq:
                            hc_instance.set_light(idx, False, 1.0)
                            time.sleep(0.14)
                            hc_instance.set_light(idx, False, 0.0)
                    else:
                        raise ValueError(f"Unknown test pattern: {name}")
                    levels = [0.0] * gpio_len
                    resp = {"ok": True, "levels": levels}

                elif cmd == "quit":
                    hc_instance.turn_off_lights(False)
                    levels = [0.0] * gpio_len
                    sys.stdout.write(json.dumps({"ok": True, "levels": levels}) + "\n")
                    sys.stdout.flush()
                    break

                else:
                    raise ValueError(f"Unknown command: {cmd}")
            except Exception as exc:
                resp = {"ok": False, "error": str(exc), "levels": levels}

            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    finally:
        try:
            hc_instance.turn_off_lights(False)
        except Exception:
            pass
        hc_instance.clean_up()


def main():
    """main"""
    if args.serve:
        serve_test_mode(hc)
        return

    hc.initialize()
    hc.network.unset_playing()

    if args.test:
        test()
        return

    if state == "cleanup":
        hc.clean_up()

    elif state == "off":
        if len(lights) != cm.hardware.gpio_len:
            for light in lights:
                light_off(light)
        else:
            hc.turn_off_lights(use_always_onoff=True)

    elif state == "on":
        if len(lights) != cm.hardware.gpio_len:
            for light in lights:
                light_on(light)
        else:
            hc.turn_on_lights(use_always_onoff=True)

    elif state == "fade":
        fade()

    elif state == "flash":
        flash()

    elif state == "random_pattern":
        random_pattern()

    elif state == "cylon":
        cylon()

    elif state == "dance":
        dance()

    elif state == "step":
        step()

    else:
        parser.print_help()


if __name__ == "__main__":

    signal.signal(signal.SIGINT, lambda x, y: sys.exit(0))

    parser = argparse.ArgumentParser()
    parser.add_argument('--state', choices=["off",
                                            "on",
                                            "flash",
                                            "fade",
                                            "random_pattern",
                                            "cylon",
                                            "dance",
                                            "step",
                                            "cleanup"],
                        help='turn off, on, flash, fade, random_pattern, cylon, '
                             'dance, step or cleanup')
    parser.add_argument('--test', action="store_true",
                        help='Run a basic hardware test')

    parser.add_argument('--light', default='-1',
                        help='the lights to act on (comma delimited list), -1 for all lights')
    parser.add_argument('--sleep', default=0.5,
                        help='how long to sleep between flashing or fading a light')
    parser.add_argument('--flashes', default=2,
                        help='the number of times to flash or fade each light')
    parser.add_argument('--lights_in_group', default=1,
                        help='number of light in a group')
    parser.add_argument('--pwm_speed', default=0.5,
                        help='time in seconds to full on or off')
    parser.add_argument('--config', default="",
                    help='Config File Override')
    parser.add_argument('--serve', action="store_true",
                        help='Run JSON-line stdin/stdout test mode controller server')

    args = parser.parse_args()

    hc = Hardware(param_config=args.config)

    state = args.state
    sleep = float(args.sleep)

    flashes = int(args.flashes)
    lights_per_group = int(args.lights_in_group)
    pwm_speed = float(args.pwm_speed)
    # use custom_channel_mapping if defined.
    ccm = False
    lights = [int(lit) for lit in args.light.split(',')]

    if -1 in lights:
        lights = range(0, cm.hardware.gpio_len)

        if cm.audio_processing.custom_channel_mapping != 0 and len(
                cm.audio_processing.custom_channel_mapping) == cm.hardware.gpio_len:
            ccm = True
            cc = [i - 1 for i in cm.audio_processing.custom_channel_mapping]
            ccm_map = dict()

            for lit in lights:
                ccm_map[lit] = [idx for idx, pin_num in enumerate(cc) if pin_num == lit]

            if len(lights) == cm.hardware.gpio_len:
                lights = range(max(cm.audio_processing.custom_channel_mapping))

    if state == "random_pattern":
        exit_event = threading.Event()

    main()
