# MINDSET_FTT_Power

FTT:Power is run through MSET. Select its input scenario with `ftt_p_scenario`
in the MSET run `.ini` file; `ftt_p_run` independently controls whether the module
is enabled. If the setting is omitted, the run defaults to `S0`. A configured
scenario without a matching `Inputs/<scenario>` directory logs a warning and
uses the `S0` inputs as its baseline.

After the first MSET year, FTT fuel demand is calculated from generation divided
by technology efficiency (`BCET`, index 12), grouped by fuel. Previous-year
physical power-sector fuel flows are scaled by total fuel-demand growth.
The `ftt_p_io_mode` setting selects the monetary feedback applied in the next
MSET year. The default, `tech_matrix`, uses generation-weighted CEFIO
technology input coefficients for all mapped commodities and also queues
employment-intensity feedback. Set `ftt_tech_matrix_exclude_own_sector` to
`False` to include electricity inputs; they are excluded by default.
The `mepd` setting retains its name for compatibility but uses
generation-derived fuel demand, not MEPD, and affects fuel commodities only.
Both modes remove overall generation growth from the IO coefficient adjustment
because the IO solve already reflects MSET output. The first FTT transition
does not queue monetary or employment feedback because its baseline is the
FTT initialization state.

The same current efficiency is used for both years, assuming each technology's
efficiency remains constant. Fuels without a mapped power technology, or with
zero previous FTT demand and positive current demand, receive no fuel-derived
change and produce a warning; the latter carry forward the previous year's
physical fuel flows. Positive FTT demand with no previous MSET physical fuel
flow is also reported; growth alone cannot create a new flow. If total generation
is zero in either year, the intensity change is undefined: a warning is logged and that
region's monetary IO coefficients are left unchanged.
