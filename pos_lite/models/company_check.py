from odoo import models


class PosLiteCompanyMixin(models.AbstractModel):
    """Company consistency check of the POS Lite records."""

    _name = 'pos.lite.company.mixin'
    _description = 'POS Lite Company Consistency'
    _check_company_auto = True

    def _check_company(self, fnames=None):
        # The check only compares companies. It reads as superuser because a
        # cashier may not read private employee data: any employee field added
        # without a public counterpart would otherwise block every sale.
        return super(PosLiteCompanyMixin, self.sudo())._check_company(fnames)
