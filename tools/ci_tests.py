"""Run each GUI test in its own process; Tk interpreters have global state."""

import argparse
import subprocess
import sys
import unittest


def cases(suite):
    for entry in suite:
        if isinstance(entry, unittest.TestSuite):
            yield from cases(entry)
        else:
            yield entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gui-only', action='store_true', help='Run after the complete non-GUI pytest suite')
    args = parser.parse_args()
    found = unittest.defaultTestLoader.discover('tests')
    core = unittest.TestSuite()
    gui = []
    for test in cases(found):
        if test.id().startswith(('test_gui.', 'test_dispersion_gui.', 'test_calibration_gui.',
                                 'test_port_ui.', 'test_ui_performance.')):
            gui.append(test.id())
        else:
            core.addTest(test)
    if not gui:
        raise RuntimeError("No desktop tests found")
    success = args.gui_only or unittest.TextTestRunner(verbosity=2).run(core).wasSuccessful()
    for test_id in gui:
        print(test_id, flush=True)
        # These two tests run the full joint calibration on hosted Intel Macs.
        full_fit = test_id.endswith((
            '.test_real_time_calibration_after_weighing_and_layout_change',
            '.test_sensor_export_calibrates_without_reading_truth_or_mutating_source',
        ))
        try:
            subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                            '-p', test_id.split('.')[0] + '.py', '-k', test_id, '-v'],
                           timeout=180 if full_fit else 45, check=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            success = False
            print(f'Failed or timed out: {test_id}', file=sys.stderr, flush=True)
    print(f"Isolated GUI tests: {len(gui)}, suite successful: {success}", flush=True)
    return not success


if __name__ == '__main__':
    raise SystemExit(main())
