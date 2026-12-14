import os
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from dashboard.models.detection.traffic_controller import TrafficLightController
from dashboard.models.detection.deep_q_learning import TrafficStateBuilder


class TrafficLightCountdownTests(unittest.TestCase):
    def test_signal_cycle_and_countdown_continue_without_cameras(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        controller.rule_controller.step = Mock(return_value=(4, {'rule_fired': 'dqn'}))
        for lane in range(4):
            controller.set_lane_available(lane, False)

        now = time.time()
        controller.current_phase = 'green'
        controller.phase_duration = 30
        controller.phase_start_time = now - 8
        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            controller.update_phase()
            remaining = [controller.get_lane_time_remaining(lane) for lane in range(4)]
            signals = controller.get_lane_signal_states()

        self.assertEqual(controller.current_phase, 'green')
        self.assertEqual(signals, {0: 'GREEN', 1: 'GREEN', 2: 'RED', 3: 'RED'})
        self.assertEqual(remaining[:2], [22, 22])
        self.assertEqual(remaining[2:], [29, 29])
        self.assertTrue(all(value > 0 for value in remaining))

    def test_red_lane_countdown_accounts_for_intervening_green_phase(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        now = time.time()
        controller.active_phase = 'NS'
        controller.active_main_lanes = [0, 1]
        controller.current_phase = 'all_red'
        controller.phase_duration = 2
        controller.phase_start_time = now - 1
        controller._phase_green_duration = Mock(return_value=15)

        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            self.assertEqual(controller.get_lane_time_remaining(2), 1)
            self.assertEqual(controller.get_lane_time_remaining(0), 23)

    def test_emergency_warning_counts_yellow_green_and_red_waits_separately(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        now = time.time()
        controller.active_phase = 'EW'
        controller.active_main_lanes = [2, 3]
        controller.current_phase = 'emergency_warning'
        controller.pending_emergency_lane = 2
        controller.phase_duration = 5
        controller.phase_start_time = now
        controller.paused_normal_state = {
            'active_phase': 'EW',
            'active_lane': 2,
            'active_main_lanes': [2, 3],
            'current_phase': 'green',
            'phase_remaining': 30,
            'buffer_locked': True,
            'lanes_served_this_cycle': [2, 3],
        }

        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            signals = controller.get_lane_signal_states()
            remaining = [controller.get_lane_time_remaining(lane) for lane in range(4)]

        self.assertEqual(signals, {0: 'RED', 1: 'RED', 2: 'GREEN', 3: 'YELLOW'})
        self.assertEqual(remaining, [67, 67, 25, 5])

    def test_red_queue_acceleration_matches_reference_rate_and_floor(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        controller.rule_controller.step = Mock(return_value=(4, {'rule_fired': 'dqn'}))
        now = time.time()
        controller.current_phase = 'green'
        controller.active_phase = 'NS'
        controller.active_main_lanes = [0, 1]
        controller.phase_duration = 60
        controller.phase_start_time = now - 20
        controller._last_phase_timer_update = now - 1
        controller.lane_stats[2]['weighted_count'] = 13
        controller.lane_stats[3]['weighted_count'] = 12

        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            controller.update_phase([0, 0, 0, 0])

        self.assertAlmostEqual(controller.phase_start_time, now - 20.5)

    def test_normal_green_duration_uses_60_to_120_second_bounds(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())

        self.assertEqual(controller._phase_green_duration('NS'), 60)
        controller.lane_stats[0]['weighted_count'] = 100
        self.assertEqual(controller._phase_green_duration('NS'), 120)

    def test_traffic_state_timing_and_weights_match_reference(self):
        self.assertEqual(TrafficStateBuilder.calculate_green_time(24, False, False), 60)
        self.assertEqual(TrafficStateBuilder.calculate_green_time(25, False, False), 60)
        self.assertEqual(TrafficStateBuilder.calculate_green_time(40, False, False), 80)
        self.assertEqual(TrafficStateBuilder.calculate_green_time(100, False, False), 120)
        self.assertEqual(
            TrafficStateBuilder.compute_weighted_count([
                {"class_name": "tricycle"},
                {"class_name": "emergency_vehicle"},
            ]),
            2,
        )

    def test_emergency_warning_transitions_directly_to_priority_green(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        now = time.time()
        controller.current_phase = 'emergency_warning'
        controller.pending_emergency_lane = 2
        controller.phase_duration = 5
        controller.phase_start_time = now - 5
        controller.lane_stats[2]['emergency_flag'] = True
        controller.lane_stats[2]['emergency_last_seen'] = now

        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            decision = controller.update_phase()

        self.assertEqual(controller.current_phase, 'green')
        self.assertTrue(controller.is_emergency_active)
        self.assertEqual(controller.phase_duration, 20)
        self.assertTrue(decision['is_emergency'])

    def test_same_pair_emergency_yields_buddy_and_restores_saved_countdown(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        controller.active_phase = 'NS'
        controller.active_lane = 0
        controller.active_main_lanes = [0, 1]
        controller.current_phase = 'green'
        controller.phase_duration = 60
        controller.phase_start_time = start
        controller._last_phase_timer_update = start
        stats = controller.lane_stats[1]
        stats['emergency_flag'] = True
        stats['emergency_first_seen'] = start
        stats['emergency_last_seen'] = start + 2

        with patch('dashboard.models.detection.traffic_controller.time.time') as clock:
            clock.return_value = start + 2
            warning = controller.update_phase()
            warning_remaining = [
                controller.get_lane_time_remaining(lane)
                for lane in range(4)
            ]

            clock.return_value = start + 7
            priority = controller.update_phase()
            priority_remaining = [
                controller.get_lane_time_remaining(lane)
                for lane in range(4)
            ]

            clock.return_value = start + 10
            stats['emergency_flag'] = False
            controller.update_phase()
            self.assertEqual(controller.current_phase, 'emergency_clear_warning')

            clock.return_value = start + 15
            resumed = controller.update_phase()

        self.assertEqual(warning['lane_signal_states'], {0: 'YELLOW', 1: 'GREEN', 2: 'RED', 3: 'RED'})
        self.assertEqual(warning_remaining, [5, 25, 95, 95])
        self.assertEqual(priority['lane_signal_states'], {0: 'RED', 1: 'GREEN', 2: 'RED', 3: 'RED'})
        self.assertEqual(priority_remaining, [25, 20, 90, 90])
        self.assertEqual(controller.current_phase, 'green')
        self.assertEqual(controller.active_phase, 'NS')
        self.assertEqual(controller.phase_duration, 58)
        self.assertEqual(resumed['lane_signal_states'], {0: 'GREEN', 1: 'GREEN', 2: 'RED', 3: 'RED'})

    def test_emergency_in_red_pair_yields_current_green_before_priority(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        controller.active_phase = 'NS'
        controller.active_lane = 0
        controller.active_main_lanes = [0, 1]
        controller.current_phase = 'green'
        controller.phase_duration = 60
        controller.phase_start_time = start
        controller._last_phase_timer_update = start
        stats = controller.lane_stats[3]
        stats['emergency_flag'] = True
        stats['emergency_first_seen'] = start
        stats['emergency_last_seen'] = start + 2

        with patch('dashboard.models.detection.traffic_controller.time.time') as clock:
            clock.return_value = start + 2
            warning = controller.update_phase()
            self.assertEqual(
                warning['lane_signal_states'],
                {0: 'YELLOW', 1: 'YELLOW', 2: 'RED', 3: 'RED'},
            )
            clock.return_value = start + 7
            priority = controller.update_phase()

        self.assertEqual(
            priority['lane_signal_states'],
            {0: 'RED', 1: 'RED', 2: 'RED', 3: 'GREEN'},
        )
        self.assertEqual(controller.paused_normal_state['active_phase'], 'NS')

    def test_emergency_lost_during_warning_resumes_without_priority_green(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        controller.active_phase = 'NS'
        controller.active_lane = 0
        controller.active_main_lanes = [0, 1]
        controller.current_phase = 'green'
        controller.phase_duration = 60
        controller.phase_start_time = start
        stats = controller.lane_stats[1]
        stats['emergency_flag'] = True
        stats['emergency_first_seen'] = start
        stats['emergency_last_seen'] = start + 2

        with patch('dashboard.models.detection.traffic_controller.time.time') as clock:
            clock.return_value = start + 2
            controller.update_phase()
            stats['emergency_flag'] = False
            clock.return_value = start + 7
            decision = controller.update_phase()

        self.assertEqual(controller.current_phase, 'green')
        self.assertFalse(controller.is_emergency_active)
        self.assertEqual(controller.active_phase, 'NS')
        self.assertEqual(controller.phase_duration, 58)
        self.assertEqual(decision['lane_signal_states'], {0: 'GREEN', 1: 'GREEN', 2: 'RED', 3: 'RED'})

    def test_queued_emergency_is_served_in_detection_order(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        controller.active_phase = 'NS'
        controller.active_lane = 0
        controller.active_main_lanes = [0, 1]
        controller.current_phase = 'green'
        controller.phase_duration = 60
        controller.phase_start_time = start
        controller._last_phase_timer_update = start
        for lane, first_seen in ((1, start), (3, start + 1)):
            stats = controller.lane_stats[lane]
            stats['emergency_flag'] = True
            stats['emergency_first_seen'] = first_seen
            stats['emergency_last_seen'] = start + 2

        with patch('dashboard.models.detection.traffic_controller.time.time') as clock:
            clock.return_value = start + 2
            controller.update_phase()
            clock.return_value = start + 7
            controller.update_phase()
            self.assertEqual(controller.emergency_lane, 1)

            clock.return_value = start + 10
            controller.lane_stats[1]['emergency_flag'] = False
            controller.update_phase()
            clock.return_value = start + 15
            handoff_warning = controller.update_phase()
            clock.return_value = start + 20
            handoff = controller.update_phase()

        self.assertEqual(controller.emergency_lane, 3)
        self.assertEqual(handoff_warning['phase'], 'emergency_handoff_warning')
        self.assertEqual(
            handoff_warning['lane_signal_states'],
            {0: 'RED', 1: 'RED', 2: 'RED', 3: 'YELLOW'},
        )
        self.assertEqual(handoff['lane_signal_states'], {0: 'RED', 1: 'RED', 2: 'RED', 3: 'GREEN'})
        self.assertEqual(controller.paused_normal_state['active_phase'], 'NS')

    def test_persistent_emergencies_rotate_with_yellow_handoffs(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        controller.active_phase = 'NS'
        controller.active_lane = 0
        controller.active_main_lanes = [0, 1]
        controller.current_phase = 'green'
        controller.phase_duration = 60
        controller.phase_start_time = start
        for lane in (1, 2):
            stats = controller.lane_stats[lane]
            stats['emergency_flag'] = True
            stats['emergency_first_seen'] = start
            stats['emergency_last_seen'] = start + 2

        with patch('dashboard.models.detection.traffic_controller.time.time') as clock:
            clock.return_value = start + 2
            controller.update_phase()
            clock.return_value = start + 7
            south_green = controller.update_phase()
            clock.return_value = start + 27
            controller.update_phase()
            clock.return_value = start + 32
            east_warning = controller.update_phase()
            east_warning_remaining = [
                controller.get_lane_time_remaining(lane)
                for lane in range(4)
            ]
            clock.return_value = start + 37
            east_green = controller.update_phase()
            clock.return_value = start + 57
            controller.update_phase()
            clock.return_value = start + 62
            south_warning = controller.update_phase()
            south_warning_remaining = [
                controller.get_lane_time_remaining(lane)
                for lane in range(4)
            ]
            clock.return_value = start + 67
            south_again = controller.update_phase()

        self.assertEqual(south_green['lane_signal_states'], {0: 'RED', 1: 'GREEN', 2: 'RED', 3: 'RED'})
        self.assertEqual(east_warning['phase'], 'emergency_handoff_warning')
        self.assertEqual(east_warning['lane_signal_states'], {0: 'RED', 1: 'RED', 2: 'YELLOW', 3: 'RED'})
        self.assertEqual(east_warning_remaining, [30, 30, 5, 95])
        self.assertEqual(east_green['lane_signal_states'], {0: 'RED', 1: 'RED', 2: 'GREEN', 3: 'RED'})
        self.assertEqual(south_warning['phase'], 'emergency_handoff_warning')
        self.assertEqual(south_warning['lane_signal_states'], {0: 'RED', 1: 'YELLOW', 2: 'RED', 3: 'RED'})
        self.assertEqual(south_warning_remaining, [30, 5, 95, 95])
        self.assertEqual(south_again['lane_signal_states'], {0: 'RED', 1: 'GREEN', 2: 'RED', 3: 'RED'})
        self.assertIsNotNone(controller.paused_normal_state)
        self.assertEqual(controller.paused_normal_state['active_phase'], 'NS')

    def test_fifo_rotation_serves_three_persistent_lanes_without_starving(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        for lane, first_seen in ((1, start), (2, start + 1), (3, start + 2)):
            stats = controller.lane_stats[lane]
            stats['emergency_flag'] = True
            stats['emergency_first_seen'] = first_seen

        self.assertEqual(controller._detected_emergency_lane(start + 10), 1)

        controller.last_emergency_lane_served = 1
        controller.emergency_exhausted_lanes.add(1)
        self.assertEqual(controller._detected_emergency_lane(start + 10), 2)

        controller.emergency_exhausted_lanes.discard(1)
        controller.last_emergency_lane_served = 2
        controller.emergency_exhausted_lanes.add(2)
        self.assertEqual(controller._detected_emergency_lane(start + 10), 3)

        controller.emergency_exhausted_lanes.discard(2)
        controller.last_emergency_lane_served = 3
        controller.emergency_exhausted_lanes.add(3)
        self.assertEqual(controller._detected_emergency_lane(start + 10), 1)

    def test_emergency_green_stops_at_twenty_seconds_and_starts_five_second_yellow(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        controller.current_phase = 'green'
        controller.is_emergency_active = True
        controller.emergency_lane = 2
        controller.active_phase = 'EW'
        controller.active_main_lanes = [2]
        controller.phase_duration = 20
        controller.phase_start_time = start
        controller.lane_stats[2]['emergency_flag'] = True

        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=start + 20.9):
            decision = controller.update_phase()

        self.assertEqual(controller.current_phase, 'emergency_clear_warning')
        self.assertEqual(controller.phase_duration, 5)
        self.assertIn(2, controller.emergency_exhausted_lanes)
        self.assertEqual(decision['lane_signal_states'], {0: 'RED', 1: 'RED', 2: 'YELLOW', 3: 'RED'})

    def test_emergency_cycle_resumes_the_saved_opposite_phase(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        start = 1000.0
        controller.active_phase = 'EW'
        controller.active_direction = 'EW'
        controller.active_lane = 2
        controller.active_main_lanes = [2, 3]
        controller.current_phase = 'green'
        controller.phase_duration = 60
        controller.phase_start_time = start
        controller._last_phase_timer_update = start
        controller.buffer_locked = False
        stats = controller.lane_stats[1]
        stats['emergency_flag'] = True
        stats['emergency_first_seen'] = start
        stats['emergency_last_seen'] = start + 2

        with patch('dashboard.models.detection.traffic_controller.time.time') as clock:
            clock.return_value = start + 2
            warning = controller.update_phase()
            self.assertEqual(warning['phase'], 'emergency_warning')
            self.assertEqual(controller.paused_normal_state['active_phase'], 'EW')

            clock.return_value = start + 7
            priority = controller.update_phase()
            self.assertTrue(priority['is_emergency'])
            self.assertEqual(controller.active_main_lanes, [1])

            clock.return_value = start + 27
            clear_warning = controller.update_phase()
            self.assertEqual(clear_warning['phase'], 'emergency_clear_warning')

            stats['emergency_flag'] = False
            clock.return_value = start + 32
            resumed = controller.update_phase()

        self.assertEqual(controller.active_phase, 'EW')
        self.assertEqual(resumed['lane_signal_states'], {0: 'RED', 1: 'RED', 2: 'GREEN', 3: 'GREEN'})

    def test_emergency_priority_countdown_uses_phase_remaining_for_every_lane(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        now = time.time()

        controller.current_phase = 'green'
        controller.is_emergency_active = True
        controller.emergency_lane = 2
        controller.active_phase = 'EW'
        controller.active_main_lanes = [2]
        controller.phase_duration = 20
        controller.phase_start_time = now - 7
        controller.paused_normal_state = {
            'active_phase': 'NS',
            'active_lane': 0,
            'active_main_lanes': [0, 1],
            'current_phase': 'green',
            'phase_remaining': 30,
            'buffer_locked': True,
            'lanes_served_this_cycle': [0, 1],
        }
        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            remaining = [
                controller.get_lane_time_remaining(lane)
                for lane in range(4)
            ]
        self.assertEqual(remaining, [18, 18, 13, 55])

    def test_normal_decision_honors_rule_controller_emergency_action(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        controller.rule_controller.step = Mock(
            return_value=(2, {'rule_fired': 'emergency_priority'})
        )

        decision = controller.make_decision([0, 0, 1, 0], time.time())

        self.assertTrue(decision['is_emergency'])
        self.assertEqual(controller.active_main_lanes, [2])
        self.assertEqual(controller.phase_duration, 20)

    def test_emergency_clear_warning_resumes_paused_normal_phase(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        now = time.time()
        controller.current_phase = 'emergency_clear_warning'
        controller.phase_duration = 5
        controller.phase_start_time = now - 5
        controller.emergency_lane = 2
        controller.paused_normal_state = {
            'active_phase': 'EW',
            'active_lane': 2,
            'active_main_lanes': [2, 3],
            'current_phase': 'green',
            'phase_remaining': 30,
            'buffer_locked': False,
            'lanes_served_this_cycle': [2, 3],
        }

        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            decision = controller.update_phase()

        self.assertEqual(controller.current_phase, 'green')
        self.assertEqual(controller.active_phase, 'EW')
        self.assertEqual(decision['lane_signal_states'], {0: 'RED', 1: 'RED', 2: 'GREEN', 3: 'GREEN'})
        self.assertEqual(controller.phase_duration, 30)

    def test_emergency_clear_warning_countdown_uses_paused_normal_phase(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        now = time.time()
        controller.current_phase = 'emergency_clear_warning'
        controller.phase_duration = 5
        controller.phase_start_time = now - 4
        controller.active_phase = 'NS'
        controller.active_lane = 1
        controller.active_main_lanes = [1]
        controller.emergency_lane = 1
        controller.paused_normal_state = {
            'active_phase': 'NS',
            'active_lane': 0,
            'active_main_lanes': [0, 1],
            'current_phase': 'green',
            'phase_remaining': 30,
            'buffer_locked': False,
            'lanes_served_this_cycle': [0, 1],
        }

        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            remaining = [
                controller.get_lane_time_remaining(lane)
                for lane in range(4)
            ]

        self.assertEqual(remaining, [1, 1, 38, 38])

        controller.paused_normal_state['active_phase'] = 'EW'
        controller.paused_normal_state['active_main_lanes'] = [2, 3]
        with patch('dashboard.models.detection.traffic_controller.time.time', return_value=now):
            remaining = [
                controller.get_lane_time_remaining(lane)
                for lane in range(4)
            ]

        self.assertEqual(remaining, [38, 1, 1, 1])

    def test_no_camera_fallback_alternates_phases(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        controller.rule_controller.step = Mock(return_value=(4, {'rule_fired': 'dqn'}))
        for lane in range(4):
            controller.set_lane_available(lane, False)
        controller.current_phase = 'all_red'
        controller.phase_duration = 0
        controller.phase_start_time = time.time() - 1

        result = controller.update_phase()

        self.assertEqual(result['main_lanes'], [2, 3])
        self.assertEqual(result['lane_signal_states'], {0: 'RED', 1: 'RED', 2: 'GREEN', 3: 'GREEN'})

    def test_emergency_requires_confirmation_and_uses_first_detection_order(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        stats = controller.lane_stats[3]
        stats['emergency_flag'] = True
        stats['emergency_first_seen'] = 98.0
        stats['emergency_last_seen'] = 99.9

        self.assertIsNone(controller._detected_emergency_lane(99.99))
        self.assertEqual(controller._detected_emergency_lane(100.0), 3)

        earlier = controller.lane_stats[2]
        earlier['emergency_flag'] = True
        earlier['emergency_first_seen'] = 97.0
        earlier['emergency_last_seen'] = 99.9
        self.assertEqual(controller._detected_emergency_lane(100.0), 2)

    def test_emergency_in_next_phase_keeps_fifo_priority_and_saves_that_phase(self):
        controller = TrafficLightController(use_pretrained=False, detector=object())
        controller.rule_controller.step = Mock(return_value=(4, {'rule_fired': 'dqn'}))
        stats = controller.lane_stats[3]
        stats['emergency_flag'] = True
        stats['emergency_first_seen'] = 98.0
        stats['emergency_last_seen'] = 99.9

        result = controller.make_decision([0, 0, 0, 0], current_time=100.0)

        self.assertTrue(controller.is_emergency_active)
        self.assertEqual(controller.active_phase, 'EW')
        self.assertTrue(result['is_emergency'])
        self.assertEqual(controller.paused_normal_state['active_phase'], 'EW')


if __name__ == '__main__':
    unittest.main()
