import threading

import numpy as np

from pymodaq.utils.data import DataFromPlugins, Axis, DataToExport
from pymodaq.utils.daq_utils import ThreadCommand
from pymodaq.control_modules.viewer_utility_classes import DAQ_Viewer_base, comon_parameters, main

from pymodaq_plugins_aseq.hardware.aseq_lr1_wrapper import DEFAULT_DLL_PATH, T_UNIT_MS
from pymodaq_plugins_aseq.hardware.aseq_lr1_client import LR1Remote, DEFAULT_PYTHON32


class DAQ_1DViewer_Aseq_lr1_bckgrd(DAQ_Viewer_base):
    """ASEQ LR1 spectrometer with optional background subtraction.

    Workflow: block the light, tick 'Subtract background' (or press 'Measure background'):
    n_avg spectra are averaged and stored as background. Unblock the light: the view now shows
    spectrum - background. Unticking the box shows the raw spectrum again.
    """

    params = comon_parameters + [
        {'title': '32-bit Python:', 'name': 'python32', 'type': 'browsepath',
         'value': DEFAULT_PYTHON32, 'filetype': True},
        {'title': 'DLL path:', 'name': 'dll_path', 'type': 'browsepath',
         'value': DEFAULT_DLL_PATH, 'filetype': True},
        {'title': 'Device number:', 'name': 'dev_number', 'type': 'int', 'value': 1, 'min': 1},
        {'title': 'N averages:', 'name': 'n_avg', 'type': 'int', 'value': 1, 'min': 1},
        {'title': 'Exposure time (ms):', 'name': 'time_exposure', 'type': 'float',
         'value': 50.0, 'min': T_UNIT_MS, 'max': 65535 * T_UNIT_MS},
        {'title': 'Actual exposure (ms):', 'name': 'actual_exposure', 'type': 'float',
         'value': 50.0, 'readonly': True},
        {'title': 'Background', 'name': 'background', 'type': 'group', 'children': [
            {'title': 'Subtract background:', 'name': 'subtract', 'type': 'bool', 'value': False},
            {'title': 'Measure background', 'name': 'measure', 'type': 'bool_push',
             'label': 'Measure', 'value': False},
            {'title': 'Status:', 'name': 'status', 'type': 'str', 'value': 'none',
             'readonly': True},
        ]},
    ]

    def ini_attributes(self):
        self.controller: LR1Remote = None
        self.x_axis = None
        self._stop = False
        self._bkg = None
        self._lock = threading.Lock()      # one command at a time on the helper process

    # -- background ------------------------------------------------------------
    def _set_bkg_status(self, text):
        self.settings.child('background', 'status').setValue(text)

    def _clear_background(self, reason=''):
        self._bkg = None
        self._set_bkg_status('none' + (f' ({reason})' if reason else ''))

    def _measure_background(self):
        if self.controller is None:
            return
        with self._lock:
            self.controller.set_exposure(self.settings['time_exposure'])
            bkg = self.controller.acquire_average(self.settings['n_avg'])
        self._bkg = bkg
        self._set_bkg_status(f"measured ({self.settings['n_avg']} avg, "
                             f"{self.controller.actual_exposure_ms():.1f} ms)")
        self.emit_status(ThreadCommand('Update_Status', ['Background measured', 'log']))

    # -- PyMoDAQ interface -----------------------------------------------------
    def commit_settings(self, param):
        name = param.name()
        if self.controller is None:
            return
        if name == 'time_exposure':
            with self._lock:
                self.controller.set_exposure(param.value())
            self.settings.child('actual_exposure').setValue(self.controller.actual_exposure_ms())
            if self._bkg is not None:
                # a background taken at another exposure time is not valid any more
                self._clear_background('exposure changed, measure again')
                self.settings.child('background', 'subtract').setValue(False)
        elif name == 'subtract':
            if param.value():
                self._measure_background()
            else:
                self._clear_background()
        elif name == 'measure' and param.value():
            self._measure_background()
            self.settings.child('background', 'measure').setValue(False)

    def ini_detector(self, controller=None):
        self.ini_detector_init(slave_controller=controller)
        if self.is_master:
            self.controller = LR1Remote(python32=self.settings['python32'],
                                        dll_path=self.settings['dll_path'],
                                        dev_number=self.settings['dev_number'])
        self.controller.set_exposure(self.settings['time_exposure'])
        self.settings.child('actual_exposure').setValue(self.controller.actual_exposure_ms())

        wl = self.controller.wavelength_axis()
        self.x_axis = Axis(label='Wavelength', units='nm', data=wl)
        self.dte_signal_temp.emit(DataToExport(
            'ASEQ_LR1', data=[DataFromPlugins(name='ASEQ LR1', data=[np.zeros_like(wl)],
                                              dim='Data1D', labels=['counts'],
                                              x_axis=self.x_axis)]))

        info = f"ASEQ LR1 ({self.controller.n_devices} device(s) found)"
        return info, True

    def close(self):
        if self.controller is not None:
            self.controller.close()
        self.controller = None

    def grab_data(self, Naverage=1, **kwargs):
        self._stop = False
        with self._lock:
            self.controller.set_exposure(self.settings['time_exposure'])
            spectrum = self.controller.acquire_average(self.settings['n_avg'],
                                                       stop_flag=lambda: self._stop)
        if spectrum is None:
            return
        if self.settings['background', 'subtract'] and self._bkg is not None:
            spectrum = spectrum - self._bkg
        self.dte_signal.emit(DataToExport(
            'ASEQ_LR1', data=[DataFromPlugins(name='ASEQ LR1', data=[spectrum],
                                              dim='Data1D', labels=['counts'],
                                              x_axis=self.x_axis)]))

    def stop(self):
        self._stop = True
        return ''


if __name__ == '__main__':
    main(__file__)
