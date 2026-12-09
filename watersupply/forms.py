"""Forms of the water panel (watersupply/views.py)."""
from django import forms

from .models import ExtractionWater


class ExtractionWellForm(forms.ModelForm):
    """
    Inline edit of the utility's figures of one well (Extraction tab of the water
    panel): the actual yearly extraction, the legal permit, the agreement, the
    pump's maximum flow, and whether the extraction is the actual or the
    demand-driven estimate. Saved through the model, so the OPEX, production and
    supply security follow (watersupply/signals.py).
    """

    class Meta:
        model = ExtractionWater
        fields = ["extraction_basis", "current_extraction_Mm3_yr", "permit_Mm3_yr",
                  "agreement_Mm3_yr", "pumpMaxFlow_m3_s"]
        labels = {
            "extraction_basis": "Extraction",
            "current_extraction_Mm3_yr": "Actual extraction (Mm³/yr)",
            "permit_Mm3_yr": "Permit (Mm³/yr)",
            "agreement_Mm3_yr": "Agreement (Mm³/yr)",
            "pumpMaxFlow_m3_s": "Pump maximum flow (m³/s)",
        }

    def clean(self):
        cleaned = super().clean()
        for name in ("current_extraction_Mm3_yr", "permit_Mm3_yr", "agreement_Mm3_yr", "pumpMaxFlow_m3_s"):
            value = cleaned.get(name)
            if value is not None and value < 0:
                self.add_error(name, "Enter a value of zero or more.")
        return cleaned
