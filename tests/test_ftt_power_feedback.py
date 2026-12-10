import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

from SourceCode.ftt_power import apply_fuel_demand_feedback


class VariableTable:
    def __init__(self):
        self.flows = pd.DataFrame([
            ['R', 'R', 93, 1, 100.0],
            ['R', 'R', 93, 2, 50.0],
            ['R', 'R', 93, 93, 25.0],
            ['R', 'R', 7, 1, 10.0],
        ], columns=['REG_imp', 'REG_exp', 'PROD_COMM', 'TRAD_COMM', 'fuel_use'])
        self.writes = {}

    def read_var_df(self, name, year):
        if name != 'energy_flows':
            raise AssertionError(f"Unexpected read: {name}")
        return self.flows.copy()

    def write_var_df(self, name, year, value):
        self.writes[(name, year)] = value.copy()


def make_model(mode='tech_matrix'):
    efficiency = np.zeros((1, 2, 13))
    efficiency[0, :, 12] = [0.5, 0.25]
    return SimpleNamespace(
        scenarios='S0',
        output={'S0': {'MEWG': np.array([[[10., 10., 20.], [10., 10., 30.]]])}},
        variables={'BCET': efficiency},
        titles={'T2TI': ['A', 'B']},
        ftt_tech_fuel_converter=pd.DataFrame({'T2TI': ['A', 'B'], 'ERTI': ['a', 'b']}),
        ftt_fuel_converter=pd.DataFrame({'TRAD_COMM': [1, 2, 93], 'ERTI': ['a', 'b', 'a']}),
        ftt_p_io_mode=mode,
        ftt_cefio_a_elec=pd.DataFrame([[1., 3.], [0., 2.], [1., 1.]],
                                      index=[1, 4, 93], columns=['A', 'B']),
        ftt_tech_matrix_exclude_own_sector=True,
        ftt_employment_coupling=mode == 'tech_matrix',
        ftt_labour_intensity=pd.Series([2., 4.], index=['A', 'B']),
        _mset_pending_fuel_io_impact=None,
        _mset_pending_employment_impact=None,
    )


class FttPowerFeedbackTests(unittest.TestCase):
    def test_tech_matrix_and_physical_feedback(self):
        model = make_model()
        variables = VariableTable()
        apply_fuel_demand_feedback(SimpleNamespace(V=variables), 2022, model, 2, ['R'])

        flows = variables.writes[('energy_flows', 2022)].set_index(['PROD_COMM', 'TRAD_COMM'])
        self.assertAlmostEqual(flows.loc[(93, 1), 'fuel_use'], 200)
        self.assertAlmostEqual(flows.loc[(93, 2), 'fuel_use'], 150)
        self.assertAlmostEqual(flows.loc[(93, 93), 'fuel_use'], 25)
        self.assertAlmostEqual(flows.loc[(7, 1), 'fuel_use'], 10)
        impact = model._mset_pending_fuel_io_impact.set_index('TRAD_COMM')
        self.assertEqual(set(impact.index), {1, 4})
        self.assertAlmostEqual(impact.loc[1, 'fuel_change_relative'], 0.1)
        self.assertAlmostEqual(impact.loc[4, 'fuel_change_relative'], 0.2)
        self.assertAlmostEqual(
            model._mset_pending_employment_impact.loc[0, 'employment_change_relative'],
            1 / 15,
        )
        self.assertEqual(set(name for name, _ in variables.writes), {'energy_flows'})

    def test_fuel_mode_uses_generation_not_mepd(self):
        model = make_model('mepd')
        variables = VariableTable()
        apply_fuel_demand_feedback(SimpleNamespace(V=variables), 2022, model, 2, ['R'])
        impact = model._mset_pending_fuel_io_impact.set_index('TRAD_COMM')
        self.assertEqual(set(impact.index), {1, 2})
        self.assertAlmostEqual(impact.loc[1, 'fuel_change_relative'], -0.2)
        self.assertAlmostEqual(impact.loc[2, 'fuel_change_relative'], 0.2)
        self.assertIsNone(model._mset_pending_employment_impact)

    def test_first_transition_does_not_queue_feedback(self):
        model = make_model()
        model._mset_pending_fuel_io_impact = 'old'
        model._mset_pending_employment_impact = 'old'
        apply_fuel_demand_feedback(SimpleNamespace(V=VariableTable()), 2021, model, 1, ['R'])
        self.assertIsNone(model._mset_pending_fuel_io_impact)
        self.assertIsNone(model._mset_pending_employment_impact)

    def test_zero_generation_and_own_sector_option(self):
        model = make_model()
        model.ftt_tech_matrix_exclude_own_sector = False
        model.output['S0']['MEWG'][:, :, 1] = 0
        with self.assertLogs('SourceCode.ftt_power', level='WARNING'):
            apply_fuel_demand_feedback(SimpleNamespace(V=VariableTable()), 2022, model, 2, ['R'])
        impact = model._mset_pending_fuel_io_impact.set_index('TRAD_COMM')
        self.assertIn(93, impact.index)
        np.testing.assert_array_equal(impact['fuel_change_relative'], 0)
        self.assertEqual(model._mset_pending_employment_impact.loc[0, 'employment_change_relative'], 0)

    def test_new_fuel_has_no_growth_without_a_previous_baseline(self):
        model = make_model('mepd')
        model.output['S0']['MEWG'][0, 0, 1] = 0
        variables = VariableTable()
        with self.assertLogs('SourceCode.ftt_power', level='WARNING'):
            apply_fuel_demand_feedback(SimpleNamespace(V=variables), 2022, model, 2, ['R'])
        impact = model._mset_pending_fuel_io_impact.set_index('TRAD_COMM')
        self.assertEqual(impact.loc[1, 'fuel_change_relative'], 0)
        flows = variables.writes[('energy_flows', 2022)].set_index(['PROD_COMM', 'TRAD_COMM'])
        self.assertEqual(flows.loc[(93, 1), 'fuel_use'], 100)

    def test_invalid_active_technology_efficiency_is_rejected(self):
        model = make_model()
        model.variables['BCET'][0, 0, 12] = 0
        with self.assertRaisesRegex(ValueError, 'Invalid FTT efficiency'):
            apply_fuel_demand_feedback(SimpleNamespace(V=VariableTable()), 2022, model, 2, ['R'])


if __name__ == '__main__':
    unittest.main()
