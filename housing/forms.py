"""Forms of the housing panel (housing/views.py)."""
from django import forms

from .models import HousingProject


class HousingProjectForm(forms.ModelForm):
    """
    Inline edit of a housing project in the panel's Projects tab. The outline
    and the generator parameters are not edited here (the neighbourhood
    generator owns them); a changed name, completion year or status still
    rebuilds or removes a generated layout through housing/signals.py.
    """

    class Meta:
        model = HousingProject
        fields = ["project_name", "project_description", "project_units", "year_expected_completion", "status"]
        labels = {
            "project_name": "Name",
            "project_description": "Description",
            "project_units": "Housing units",
            "year_expected_completion": "Expected completion",
            "status": "Status",
        }
        widgets = {"project_description": forms.Textarea(attrs={"rows": 2})}

    def clean_project_units(self):
        units = self.cleaned_data["project_units"]
        if units is not None and units < 0:
            raise forms.ValidationError("The number of units cannot be negative.")
        return units

    def clean_year_expected_completion(self):
        year = self.cleaned_data["year_expected_completion"]
        if year is not None and not 1800 <= year <= 2200:
            raise forms.ValidationError("Enter a year between 1800 and 2200.")
        return year
