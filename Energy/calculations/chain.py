"""
Pure equations of the Energy sector shared by stored models and dashboards.

Household energy cost: the mean gas and electricity use per dwelling of a neighborhood (CBS Wijken en Buurten)
priced with the national consumer tariffs of the year (CBS 85592NED, Energy.EnergyTariff).
"""

# Energy quote above which a household is commonly said to be in energy poverty: 10 % of its income spent on
# energy (Boardman, B. (1991) Fuel Poverty: From Cold Homes to Affordable Warmth. London: Belhaven Press).
ENERGY_POVERTY_QUOTE_PCT = 10.0

ENERGY_COST_METHOD = ("mean gas m3 and electricity kWh per dwelling (CBS Wijken en Buurten) x CBS 85592NED consumer "
                      "tariffs incl. VAT, fixed gas charges for the gas-connected share of dwellings (v1)")


def tariff_dict(tariff):
    """The price fields of an Energy.EnergyTariff (or None) as a plain dict, for the pure functions below."""
    if tariff is None:
        return None
    fields = ("year", "gasTransport_EUR_yr", "gasFixed_EUR_yr", "gasVariable_EUR_m3", "gasTax_EUR_m3",
              "elecTransport_EUR_yr", "elecFixed_EUR_yr", "elecVariable_EUR_kWh", "elecTax_EUR_kWh",
              "taxReduction_EUR_yr")
    return {f: getattr(tariff, f) for f in fields}


def household_energy_cost(gas_m3, electricity_kwh, tariff, gas_free_pct=None):
    """
    {'gas', 'electricity', 'total'} EUR a year of a mean dwelling, None without a tariff or without both uses.

    gas  = (transport + fixed) x share of dwellings with a gas connection + m3 x (contract price + energy tax)
    elec = transport + fixed + kWh x (contract price + energy tax) + tax reduction (negative, per connection)
    total = max(gas + elec, 0): the tax reduction is set off against the whole energy bill.

    DAG edge: Energy_Cost -> Income_Expenses
    """
    if not tariff or (gas_m3 is None and electricity_kwh is None):
        return None
    connected = 1.0 - min(max(gas_free_pct or 0.0, 0.0), 100.0) / 100.0
    gas = 0.0
    if gas_m3:
        gas = ((tariff["gasTransport_EUR_yr"] + tariff["gasFixed_EUR_yr"]) * connected
               + gas_m3 * (tariff["gasVariable_EUR_m3"] + tariff["gasTax_EUR_m3"]))
    elec = 0.0
    if electricity_kwh is not None:
        elec = (tariff["elecTransport_EUR_yr"] + tariff["elecFixed_EUR_yr"]
                + electricity_kwh * (tariff["elecVariable_EUR_kWh"] + tariff["elecTax_EUR_kWh"])
                + tariff["taxReduction_EUR_yr"])
    return {"gas": gas, "electricity": elec, "total": max(gas + elec, 0.0)}


def pump_electricity_price_EUR_kWh(tariff):
    """
    EUR/kWh an installation (a well pump, a treatment plant) pays for the electricity it draws: the contract price
    plus the energy tax and ODE levy of the year's consumer tariff (CBS 85592NED incl. VAT). The per-connection
    charges (transport, fixed delivery, tax reduction) belong to a household connection and are left out.
    None without a tariff (the caller then keeps its stored cost or its assumed default).

    DAG edge: Energy_Cost -> Energy_Consumption
    """
    if not tariff:
        return None
    return tariff["elecVariable_EUR_kWh"] + tariff["elecTax_EUR_kWh"]


def expense_quote_pct(cost, income):
    """Yearly cost as % of the yearly income; None without either."""
    if cost is None or not income:
        return None
    return 100.0 * cost / income
