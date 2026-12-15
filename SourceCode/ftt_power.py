# -*- coding: utf-8 -*-
"""
Created on Fri Nov 28 11:17:44 2025

Script serves as main interface between MSET and FTT-Power.

@author: hartv
"""

import pandas as pd
import numpy as np
import re
from pathlib import Path

from SourceCode.ftt_common import export_ftt_results, solve_and_store
import logging

# MWIY is in mUSD(2023). Convert to th USD 2019, the unit of MSET's investment variables.
# CPI taken from US Bureau of Labor Statistics, CPI for All Urban Consumers (CPI-U)
USD_2019_TO_USD_2023 = 304.702 / 255.657
FTT_INVESTMENT_TO_TH_USD = 1000 / USD_2019_TO_USD_2023


def setup_ftt_power(mset):
    """Build the FTT-Power run and solve the years before MSET starts."""
    from MINDSET_FTT_Power.SourceCode.model_class import ModelRun as FTTRun

    _validate_ftt_p_scenario(mset.ftt_p_scenario)
    mset.ftt_model = FTTRun(model_end=mset.model_end, scenario=mset.ftt_p_scenario)
    ftt_model = mset.ftt_model
    _ftt_not_in_mset = [r for r in ftt_model.titles['RTI_short'] if r not in mset.EXOG_VARS.R_list]
    if _ftt_not_in_mset:
        raise ValueError(
            f"FTT regions {_ftt_not_in_mset} are not MSET regions (EXOG_VARS.R). "
            "Their FTT signal would be dropped silently; check the region aggregation of the FTT inputs "
            "against MSET's (see MINDSET_FTT_Power/Utilities/titles).")
    ftt_model.ftt_start = min(ftt_model.timeline)
    setup_years = np.arange(ftt_model.ftt_start, min(mset.years))
    ftt_model.ftt_fuel_converter = pd.read_csv('MINDSET_FTT_Power/Utilities/ftt_to_mindset_fuels.csv')
    ftt_model.ftt_tech_converter = pd.read_csv('MINDSET_FTT_Power/Utilities/ftt_to_mindset_technology.csv')
    ftt_model.ftt_tech_fuel_converter = pd.read_csv('MINDSET_FTT_Power/Utilities/titles/converters.csv')
    ftt_model.ftt_inv_converter = pd.read_csv('MINDSET_FTT_Power/Utilities/ftt_technology_investment_converter.csv')
    ftt_model.ftt_inv_converter = ftt_model.ftt_inv_converter.set_index('PROD_COMM')
    ftt_model.investment = dict()

    _t2ti_list = list(ftt_model.titles['T2TI'])
    ftt_model.fuel_to_tech_idxs = {}
    for _, row in ftt_model.ftt_tech_fuel_converter.iterrows():
        ftt_model.fuel_to_tech_idxs.setdefault(row['ERTI'], []).append(_t2ti_list.index(row['T2TI']))

    ftt_model.ftt_p_io_mode = mset.ftt_p_io_mode
    ftt_model.ftt_tech_matrix_exclude_own_sector = mset.ftt_tech_matrix_exclude_own_sector
    ftt_model.ftt_employment_coupling = mset.ftt_p_io_mode == 'tech_matrix'
    if mset.ftt_p_io_mode == 'tech_matrix':
        _a_elec = pd.read_csv(
            'Data/MSET_data/Energy_IO/A_elec_MSET_FTT_12.csv', index_col=0
        )
        assert set(_a_elec.columns) == set(_t2ti_list), \
            "Energy_IO A_elec technologies do not match FTT's T2TI titles"
        ftt_model.ftt_cefio_a_elec = _a_elec.reindex(columns=_t2ti_list).fillna(0.0)

        _l_elec = pd.read_csv(
            'Data/MSET_data/Energy_IO/L_elec_MSET_FTT_12.csv', index_col=0
        )
        assert set(_t2ti_list) <= set(_l_elec.index), \
            "Energy_IO L_elec lacks technologies of FTT's T2TI titles"
        ftt_model.ftt_labour_intensity = (
            _l_elec.reindex(_t2ti_list)['labour_intensity'].fillna(0.0)
        )

    for y, year in enumerate(setup_years):
        solve_and_store(ftt_model, year, y)
        ftt_model.investment[year] = ftt_investment_by_mrio_sector(ftt_model, y)
        ftt_model.investment[year] = ftt_model.investment[year] * FTT_INVESTMENT_TO_TH_USD


def _per_unit_growth(x_t, x_t0, current_total_generation, previous_total_generation):
    """Relative change of x per unit of total generation: (x_t/current_total_generation)/(x_t0/previous_total_generation) - 1.

    x has regions on axis 0 (1-D, or 2-D with commodities on axis 1); gen is (n_reg,).
    Dividing out total generation keeps FTT's demand-driven growth out of the signal: MSET's
    IO solve already scales sector 93's inputs with its output, so only the mix effect is
    applied to the coefficients. Returns 0 where the ratio is undefined.

    Args:
        x_t (np.ndarray): Current-year values by region, optionally with a
            second dimension for commodities or technologies.
        x_t0 (np.ndarray): Previous-year values with the same shape as ``x_t``.
        current_total_generation (np.ndarray): Current-year total generation by
            region.
        previous_total_generation (np.ndarray): Previous-year total generation
            by region.

    Returns:
        np.ndarray: Relative per-unit-generation change, with the same shape as
        ``x_t``; undefined ratios are set to zero.
    """
    shape = (-1,) + (1,) * (np.ndim(x_t) - 1)
    previous_total_generation = np.reshape(previous_total_generation, shape)
    num = x_t * previous_total_generation
    den = x_t0 * np.reshape(current_total_generation, shape)
    return np.divide(num, den, out=np.ones_like(num, dtype=float), where=(den != 0) & (previous_total_generation != 0)) - 1.0


def _normalise_t2ti_name(name):
    """Remove a leading numeric label and separator from an FTT technology name."""
    return re.sub(r'^\s*\d+\s*[.\-:]?\s*', '', str(name))

def _validate_ftt_p_scenario(scenario_name):
    """Ensure that the FTT:Power scenario name is a single, non-empty string."""
    if not scenario_name:
        raise ValueError("The 'ftt_p_scenario' setting must not be empty when FTT:Power is enabled.")
    if ',' in scenario_name:
        raise ValueError("MSET-coupled FTT:Power supports one scenario; do not use a comma-separated list.")



def ftt_investment_by_mrio_sector(ftt_model, ftt_yr_idx):
    """
    Map FTT's MWIY (investment by technology) to MRIO sectors via
    ftt_inv_converter.

    Args:
        ftt_model (FTT model): The FTT model object
        ftt_yr_idx (int): index of the current year in FTT's time dimension

    Returns:
        investment_by_mrio_sector (np.ndarray): array of shape (n_reg, n_mrio_sectors)

    """
    investment_by_tech = ftt_model.output[ftt_model.scenarios]['MWIY'][:, :, ftt_yr_idx]
    converter_cols = list(ftt_model.ftt_inv_converter.columns)
    converter_keys = [_normalise_t2ti_name(name) for name in converter_cols]
    title_keys = [_normalise_t2ti_name(name) for name in ftt_model.titles['T2TI']]

    if len(set(title_keys)) != len(title_keys):
        raise ValueError(f"Duplicate T2TI titles after normalisation: {title_keys}")
    if len(set(converter_keys)) != len(converter_keys):
        raise ValueError(f"Duplicate converter columns after normalisation: {converter_keys}")

    # Check that all converter columns are present in T2TI titles
    missing = sorted(set(converter_keys) - set(title_keys))
    if missing:
        raise ValueError(f"FTT investment converter columns missing from T2TI titles: {missing}")

    investment_by_mrio_sector = (
        pd.DataFrame(investment_by_tech, columns=title_keys)[converter_keys].to_numpy()
    )
    return (np.array(ftt_model.ftt_inv_converter)[np.newaxis, :, :] *
            investment_by_mrio_sector[:, np.newaxis, :]).sum(axis=2)

def set_electricity_demand(ftt_model, ener_base, ftt_yr_idx, region_codes):
    """Write MSET electricity demand to FTT's MEWD and MEWDX inputs in PJ.

    Args:
        ftt_model: FTT model whose inputs are updated in place.
        ener_base (pd.DataFrame): Current-year energy balance in TJ.
        ftt_yr_idx (int): Current year index in FTT's time dimension.
        region_codes (list): FTT region codes in output-array order.
    """
    # Get electricity demand and convert TJ to PJ
    elec_demand_pj = (
        ener_base.loc[ener_base.TRAD_COMM == 93]
        .groupby('REG_imp')
        .sum()['fuel_use'] / 1000
    )
    ftt_scenario = ftt_model.scenarios
    # Get the index of electricity
    elec_idx = ftt_model.titles['JTI'].index('8 Electricity')
    # Assign electricity demand to FTT
    elec_demand_vals = elec_demand_pj[region_codes].values
    ftt_model.input[ftt_scenario]['MEWD'][:, elec_idx, ftt_yr_idx] = elec_demand_vals
    ftt_model.input[ftt_scenario]['MEWDX'][:, elec_idx, ftt_yr_idx] = elec_demand_vals



def set_fuel_price_changes(self, year, ftt_model, IO_model,
                            n_regions, n_techs, region_codes):
    """Set trade-weighted fuel-price changes on the FTT model after 2019.
    
    Limitations:
        - Nuclear receives no fuel-price change: its fuel sector (29) is not in
          ftt_to_mindset_fuels.csv, so no trade flows are selected for it.
        - Exporter prices are weighted by the fuel purchases of all sectors in
          the importing region, not only those of the power sector (93).

    Args:
        self: MSET model providing price changes through its variable table.
        year (int): Current simulation year.
        ftt_model: FTT model receiving the price-change array.
        IO_model: Input-output model providing trade-flow weights in IND_BASE.
        n_regions (int): Number of FTT regions.
        n_techs (int): Number of FTT technologies.
        region_codes (list): FTT region codes in output-array order.

    """

    # fuel_price_index_change is stored on the model object (_mset_fuel_price_index_change).
    # model_class.py accumulates it into the cumulative FPIX before calling ftt_p_solve each year.
    if year > 2019:
        # Assess price changes by FTT fuels.
        # delta_price_yoy contains year-on-year price changes.
        # z_bp weights exporter price changes when aggregating by importing region.
        fuel_trade_flows = IO_model.IND_BASE.loc[
            IO_model.IND_BASE.index.get_level_values('TRAD_COMM').isin(
                ftt_model.ftt_fuel_converter.TRAD_COMM),'z_bp'].copy()
        domestic_price_changes = self.V.read_var(
            'delta_price_yoy', year, as_df=True
        ).rename(columns={'delta_price_yoy': 'dp'})
        fuel_price_changes_by_exporter = domestic_price_changes.loc[
            domestic_price_changes.PROD_COMM.isin(ftt_model.ftt_tech_converter.PROD_COMM)
        ].copy()
        # Match each fuel trade to the exporter's price change for that same fuel.
        merged_fuel_prices = pd.merge(
            fuel_trade_flows.reset_index(),
            fuel_price_changes_by_exporter,
            left_on=['REG_exp', 'TRAD_COMM'],
            right_on=['REG_imp', 'PROD_COMM'],
            how='inner',
            suffixes=('', '_y')
        )

        # Year-on-year fractional change in fuel price per (region, T2TI technology); feeds FTT's cumulative FPIX.
        fuel_price_index_change = np.zeros((n_regions, n_techs))

        for tech, sectors in ftt_model.ftt_tech_converter.groupby('T2TI'):
            sector_price_changes = merged_fuel_prices.loc[
                merged_fuel_prices.TRAD_COMM.isin(sectors.PROD_COMM)
            ]
            if sector_price_changes.empty:
                continue  # No traded fuel mapped to this technology; its change stays 0
            weighted_price_change = (
                sector_price_changes.groupby("REG_imp", group_keys=False, dropna=False)
                .apply(
                    lambda g: (g["dp"] * g["z_bp"]).sum() / g["z_bp"].sum()
                    if g["z_bp"].sum() != 0
                    else 0,
                    include_groups=False
                )
            )
            technology_idx = ftt_model.titles['T2TI'].index(tech)
            weighted_price_change = weighted_price_change.reindex(region_codes).fillna(0.0)
            fuel_price_index_change[:, technology_idx] = weighted_price_change.values

        ftt_model._mset_fuel_price_index_change = fuel_price_index_change


def set_carbon_prices(ftt_model, Scenario, region_codes):
    """Map power-sector carbon prices to FTT's regional USD2023/tCO2 prices.

    Average exporter entries within each fuel first, then average the explicitly
    specified fuels equally. Warn if fuel prices differ within a region.
    An all-zero MSET policy leaves the FTT scenario price in control.
    """
    fuels = ftt_model.ftt_fuel_converter.TRAD_COMM
    fuels = fuels[fuels != 93]
    power_carbon_prices = Scenario.tax_rate.loc[
        (Scenario.tax_rate.PROD_COMM == 93)
        & Scenario.tax_rate.TRAD_COMM.isin(fuels)
        & Scenario.tax_rate.REG_imp.isin(region_codes)
    ]
    if power_carbon_prices.empty:
        ftt_model._mset_reppx = None
        return
    fuel_prices = power_carbon_prices.groupby(['REG_imp', 'TRAD_COMM']).ctax.mean()
    regional_prices = fuel_prices.groupby(level='REG_imp').agg(['min', 'max', 'mean'])
    differing = regional_prices.loc[
        ~np.isclose(regional_prices['min'], regional_prices['max'])
    ]
    if not differing.empty:
        logging.getLogger(__name__).warning(
            "FTT:Power requires one carbon price per region, but prices differ "
            "across fuels in %s. Using the unweighted mean of specified fuel "
            "prices (USD2019/tCO2): %s.",
            ', '.join(map(str, differing.index)), differing['mean'].to_dict(),
        )
    prices = (
        regional_prices['mean'].reindex(region_codes).fillna(0.0).to_numpy()
        * USD_2019_TO_USD_2023
    )
    ftt_model._mset_reppx = prices if np.any(prices != 0) else None


def _power_fuel_demand(generation, efficiency, tech_fuel_converter, tech_titles):
    """Calculate FTT fuel use by region from power generation.

    Args:
        generation (np.ndarray): Generation in GWh, shaped as regions by
            technologies.
        efficiency (np.ndarray): Technology efficiencies with the same shape as
            generation.
        tech_fuel_converter (pd.DataFrame): Mapping with T2TI technology names
            and ERTI fuel codes.
        tech_titles (list): FTT technology names.

    Returns:
        dict: Maps each ERTI fuel code to a one-dimensional array of regional
        fuel demand in PJ.
    """
    converter = tech_fuel_converter
    if converter['T2TI'].duplicated().any():
        raise ValueError("FTT technology-to-fuel mapping contains duplicate technologies")
    unknown = set(converter['T2TI']) - set(tech_titles)
    if unknown:
        raise ValueError(f"Unknown FTT technologies in fuel mapping: {sorted(unknown)}")
    if generation.shape != efficiency.shape or generation.shape[1] != len(tech_titles):
        raise ValueError("FTT generation and efficiency dimensions do not match technology titles")

    demand = {}
    for fuel, technologies in converter.groupby('ERTI'):
        indices = [tech_titles.index(tech) for tech in technologies['T2TI']]
        gen = generation[:, indices]
        eff = efficiency[:, indices]
        if not np.isfinite(gen).all() or (gen < 0).any():
            raise ValueError(f"Invalid FTT generation for fuel {fuel}")
        if np.logical_and(gen > 0, (~np.isfinite(eff)) | (eff <= 0)).any():
            raise ValueError(f"Invalid FTT efficiency for active technologies using {fuel}")
        demand[fuel] = np.divide(
            gen * 0.0036, eff, out=np.zeros_like(gen, dtype=float), where=gen > 0
        ).sum(axis=1)
    return demand


def _fuel_demand_growth(ftt_model, ftt_yr_idx, year, region_codes):
    """Calculate current and previous FTT fuel-demand growth by MSET commodity.

    Fuel-demand growth scales physical MSET energy flows. Intensity growth adjusts
    that signal for total generation and is used for fuel-derived IO feedback.

    Args:
        ftt_model: FTT model providing generation, efficiency, and fuel mappings.
        ftt_yr_idx (int): Current year index in FTT's time dimension.
        year (int): Current simulation year, used in diagnostic messages.
        region_codes (list): Region codes in the row order of FTT output arrays.

    Returns:
        growth_by_commodity (dict): Maps MSET TRAD_COMM codes to regional
            growth-factor Series.
        intensity_growth_by_commodity (dict): Maps those commodity codes to
            regional Series of per-unit-generation growth factors.
        demand_by_commodity (dict): Maps those commodity codes to current
            regional FTT fuel-demand arrays in PJ.
    """
    generation = ftt_model.output[ftt_model.scenarios]['MEWG']
    current_generation = generation[:, :, ftt_yr_idx]
    previous_generation = generation[:, :, ftt_yr_idx - 1]
    for values in (previous_generation, current_generation):
        if not np.isfinite(values).all() or (values < 0).any():
            raise ValueError("Invalid FTT generation for fuel feedback")
    current_total = current_generation.sum(axis=1)
    previous_total = previous_generation.sum(axis=1)
    valid_generation = (current_total > 0) & (previous_total > 0)
    if not valid_generation.all():
        logging.getLogger(__name__).warning(
            "FTT has zero total generation in the current or previous year in %s "
            "(%s); leaving monetary IO coefficients unchanged.",
            year, ', '.join(np.asarray(region_codes)[~valid_generation]),
        )
    efficiency = ftt_model.variables['BCET'][:, :, 12]
    converter = ftt_model.ftt_tech_fuel_converter
    titles = list(ftt_model.titles['T2TI'])
    current = _power_fuel_demand(current_generation, efficiency, converter, 
                                titles)
    previous = _power_fuel_demand(previous_generation, efficiency, converter, 
                                titles)

    growth_by_commodity = {}
    intensity_growth_by_commodity = {}
    demand_by_commodity = {}
    for commodity, fuels in ftt_model.ftt_fuel_converter.groupby('TRAD_COMM'):
        # Skip electricity commodity (93)
        if commodity == 93:
            continue
        missing = set(fuels.ERTI) - current.keys()
        if missing:
            logging.getLogger(__name__).warning(
                "No FTT power technology mapped to fuel(s) %s for MSET fuel commodity %s; "
                "not applying physical or fuel-derived IO feedback in %s.",
                sorted(missing), commodity, year,
            )
            continue
        current_demand = sum(current[fuel] for fuel in fuels.ERTI)
        previous_demand = sum(previous[fuel] for fuel in fuels.ERTI)
        newly_used = (previous_demand == 0) & (current_demand > 0)
        if newly_used.any():
            logging.getLogger(__name__).warning(
                "FTT fuel demand has a zero previous baseline for MSET fuel commodity %s "
                "in %s (%s); carrying forward prior energy flows and leaving "
                "fuel-derived IO coefficients unchanged.",
                commodity, year, ', '.join(np.asarray(region_codes)[newly_used]),
            )
        growth = np.divide(current_demand, previous_demand,
                           out=np.ones_like(current_demand), where=previous_demand != 0)
        intensity_growth = np.divide(
            growth * previous_total, current_total,
            out=np.ones_like(current_demand),
            where=valid_generation & (previous_demand != 0),
        )
        growth_by_commodity[commodity] = pd.Series(growth, index=region_codes)
        intensity_growth_by_commodity[commodity] = pd.Series(intensity_growth,
                                                             index=region_codes)
        demand_by_commodity[commodity] = current_demand
    return growth_by_commodity, intensity_growth_by_commodity, demand_by_commodity


def _apply_physical_fuel_feedback(variables, year, region_codes, growth_by_commodity,
                                  demand_by_commodity):
    """Scale prior-year power-sector fuel flows into the current energy balance.

    Args:
        variables: MSET variable table containing yearly energy_flows data.
        year (int): Current simulation year.
        region_codes (list): Region codes in the order used by growth values.
        growth_by_commodity (dict): Maps MSET TRAD_COMM codes to regional
            growth-factor Series.
        demand_by_commodity (dict): Maps those commodity codes to current
            regional FTT fuel-demand arrays in PJ, used to identify missing
            baselines.

    Returns:
        None: Updates and writes the current year's energy_flows in place.
    """
    previous = variables.read_var_df('energy_flows', year - 1)
    previous_power = previous.loc[previous.PROD_COMM == 93].copy()
    index = ['REG_imp', 'REG_exp', 'PROD_COMM', 'TRAD_COMM']
    current = variables.read_var_df('energy_flows', year).set_index(index).sort_index()
    for commodity, growth in growth_by_commodity.items():
        flows = previous_power.loc[previous_power.TRAD_COMM == commodity].copy()
        prior_by_region = flows.groupby('REG_imp')['fuel_use'].sum().reindex(region_codes, fill_value=0)
        missing_baseline = (prior_by_region.to_numpy() == 0) & (demand_by_commodity[commodity] > 0)
        if missing_baseline.any():
            logging.getLogger(__name__).warning(
                "MSET has no previous power-sector fuel use for commodity %s in %s "
                "(%s); growth cannot create a physical fuel flow.",
                commodity, year, ', '.join(np.asarray(region_codes)[missing_baseline]),
            )
        flows['fuel_use'] = flows['fuel_use'] * flows['REG_imp'].map(growth)
        flows['PROD_COMM'] = flows['PROD_COMM'].astype(int)
        flows['TRAD_COMM'] = flows['TRAD_COMM'].astype(int)
        current.update(flows.set_index(index))
    variables.write_var_df('energy_flows', year, current.reset_index())


def apply_fuel_demand_feedback(self, year, ftt_model, ftt_yr_idx, region_codes):
    """Update power-sector fuel flows and queue FTT feedback for the next year.

    Physical fuel flows are scaled using FTT fuel-demand growth. Depending on
    the configured IO mode, generation-weighted technology inputs or fuel-demand
    intensity changes are queued for MSET's next year. Employment-intensity
    changes are queued when employment coupling is enabled and data is
    available.

    Args:
        self: MSET model whose variable table is updated and whose queued
            feedback is stored on ftt_model.
        year (int): Current simulation year.
        ftt_model: FTT model providing generation and coupling data; pending IO
            and employment feedback are stored on this object.
        ftt_yr_idx (int): Current year index in FTT's time dimension.
        region_codes (list): Region codes in the row order of FTT output arrays.

    Returns:
        None: Updates MSET's energy_flows for the current year and queues
            pending IO and employment feedback for the next year on ftt_model.

    """
    growth, intensity_growth, demand = _fuel_demand_growth(
        ftt_model, ftt_yr_idx, year, region_codes
    )
    _apply_physical_fuel_feedback(self.V, year, region_codes, growth, demand)

    generation = ftt_model.output[ftt_model.scenarios]['MEWG']
    current = generation[:, :, ftt_yr_idx]
    previous = generation[:, :, ftt_yr_idx - 1]
    current_total = current.sum(axis=1)
    previous_total = previous.sum(axis=1)

    # FTT's initial state is not a real observation for monetary feedback.
    if ftt_yr_idx == 1:
        ftt_model._mset_pending_fuel_io_impact = None
    elif ftt_model.ftt_p_io_mode == 'tech_matrix':
        matrix = ftt_model.ftt_cefio_a_elec
        change = _per_unit_growth(
            current @ matrix.T.values, previous @ matrix.T.values,
            current_total, previous_total,
        )
        codes = matrix.index.to_numpy().astype(int)
        keep = (matrix.values != 0).any(axis=1)
        if ftt_model.ftt_tech_matrix_exclude_own_sector:
            keep &= codes != 93
        ftt_model._mset_pending_fuel_io_impact = (
            pd.DataFrame(change[:, keep], index=region_codes, columns=codes[keep])
            .rename_axis(index='REG_imp', columns='TRAD_COMM')
            .stack().rename('fuel_change_relative').reset_index()
        )
    else:
        rows = [
            pd.DataFrame({
                'REG_imp': factors.index,
                'TRAD_COMM': int(commodity),
                'fuel_change_relative': factors.values - 1.0,
            })
            for commodity, factors in intensity_growth.items()
        ]
        ftt_model._mset_pending_fuel_io_impact = (
            pd.concat(rows, ignore_index=True) if rows
            else pd.DataFrame(columns=['REG_imp', 'TRAD_COMM', 'fuel_change_relative'])
        )

    labour = getattr(ftt_model, 'ftt_labour_intensity', None)
    if ftt_yr_idx == 1 or not ftt_model.ftt_employment_coupling or labour is None:
        ftt_model._mset_pending_employment_impact = None
    else:
        labour_vector = labour.reindex(list(ftt_model.titles['T2TI'])).fillna(0.0).values
        change = _per_unit_growth(
            current @ labour_vector, previous @ labour_vector,
            current_total, previous_total,
        )
        ftt_model._mset_pending_employment_impact = pd.DataFrame({
            'REG_imp': region_codes,
            'PROD_COMM': 93,
            'employment_change_relative': change,
        })


def solve_year_ftt_power(self, year, ftt_model, Scenario, ener_base,
                         IO_model, model_start, model_end):
    """Run one year of FTT:Power and feed its results back into MSET.

    Feeds MSET electricity demand, fuel-price changes (after 2019), and
    power-sector carbon prices into FTT, then rescales MSET's power-sector fuel
    flows using generation-derived fuel demand. IO and employment feedback
    are queued for the following year.

    Args:
        year (int): Current simulation year.
        ftt_model (MINDSET_FTT_Power.SourceCode.model_class.ModelRun): FTT model
            run, mutated in place.
        Scenario (SourceCode.scenario.scenario): Supplies tax_rate for carbon
            prices.
        ener_base (pd.DataFrame): Current-year energy balance (TJ) for 
            electricity demand.
        IO_model (SourceCode.InputOutput.IO): Provides IND_BASE for fuel-price
            weights.
        model_start (int): First model year; fuel feedback is applied for later 
            years.
        model_end (int): Last model year; FTT output is pickled in this year.

    Returns:
        ftt_model: The updated FTT model.

    """
    n_regions = len(ftt_model.titles['RTI'])
    n_techs = len(ftt_model.titles['T2TI'])
    region_codes = list(ftt_model.titles['RTI_short'])
    ftt_yr_idx = year - ftt_model.ftt_start

    set_electricity_demand(ftt_model, ener_base, ftt_yr_idx, region_codes)
    set_fuel_price_changes(
        self, year, ftt_model, IO_model, n_regions, n_techs, region_codes
    )
    set_carbon_prices(ftt_model, Scenario, region_codes)

    # Solve FTT for the current year and store results in ftt_model.output
    ftt_model.variables, ftt_model.lags = ftt_model.solve_year(
        year, ftt_yr_idx, ftt_model.scenarios
    )
    ftt_model.store_output(ftt_yr_idx, ftt_model.scenarios)

    if year > model_start:
        apply_fuel_demand_feedback(
            self, year, ftt_model, ftt_yr_idx, region_codes
        )

    # Assess investment
    ftt_model.investment[year] = ftt_investment_by_mrio_sector(ftt_model, ftt_yr_idx)
    # Convert mUSD 2023 to th USD 2019 (MSET investment units)
    ftt_model.investment[year] = ftt_model.investment[year] * FTT_INVESTMENT_TO_TH_USD

    # Export results in the last year
    if year == model_end:
        export_ftt_results(ftt_model, Path('.') / 'MINDSET_FTT_Power' / 'Output')
            
    return ftt_model
