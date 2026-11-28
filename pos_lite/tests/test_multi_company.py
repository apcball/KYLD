"""Two companies side by side: records, numbers, taxes and the terminal."""

import json

from odoo.exceptions import AccessError, UserError
from odoo.tests import common, new_test_user, tagged



class MultiCompanyCommon:

    @classmethod
    def _setup_companies(cls):
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({
            'name': 'POS Lite Test Company B', 'vat': '0000000000002',
            'phone': '000-000-0002',
        })
        cls.env.user.company_ids |= cls.company_b
        cls.env = cls.env(context=dict(
            cls.env.context,
            allowed_company_ids=[cls.company_a.id, cls.company_b.id]))
        # a new company has no chart of accounts: give it the same template
        cls.env['account.chart.template'].try_loading(
            cls.company_a.chart_template or 'generic_coa',
            company=cls.company_b, install_demo=False)
        cls.shop_a = cls._setup_shop(cls.company_a, 'A')
        cls.shop_b = cls._setup_shop(cls.company_b, 'B')
        cls.product = cls.env['product.product'].create({
            'name': 'MC Shared Service', 'type': 'service', 'sale_ok': True,
            'can_be_pos': True, 'list_price': 100.0, 'company_id': False,
            'taxes_id': [(5, 0, 0)],
        })

    @classmethod
    def _setup_shop(cls, company, tag):
        env = cls.env(context=dict(cls.env.context, allowed_company_ids=[
            company.id] + [c.id for c in (cls.company_a, cls.company_b) if c != company]))
        warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        location = env['stock.location'].create({
            'name': 'MC Location %s' % tag, 'usage': 'internal',
            'location_id': warehouse.lot_stock_id.id, 'company_id': company.id,
        })
        pricelist = env['product.pricelist'].create({
            'name': 'MC Pricelist %s' % tag, 'company_id': company.id,
            'currency_id': company.currency_id.id,
        })
        journal = env['account.journal'].create({
            'name': 'MC Cash %s' % tag, 'type': 'cash', 'code': 'MC%s' % tag,
            'company_id': company.id,
        })
        config = env['pos.lite.config'].create({
            'name': 'MC Config %s' % tag, 'company_id': company.id,
            'warehouse_id': warehouse.id, 'location_id': location.id,
            'pricelist_id': pricelist.id, 'journal_id': journal.id,
        })
        employee = env['hr.employee'].create({
            'name': 'MC Seller %s' % tag, 'company_id': company.id,
        })
        session = env['pos.lite.session'].create({
            'config_id': config.id, 'employee_id': employee.id,
            'employee_ids': [(6, 0, employee.ids)], 'company_id': company.id,
        })
        return {
            'warehouse': warehouse, 'location': location, 'pricelist': pricelist,
            'journal': journal, 'config': config, 'employee': employee,
            'session': session,
        }

    def _vals(self, company, shop, **extra):
        return dict({
            'company_id': company.id, 'channel': 'walkin',
            'warehouse_id': shop['warehouse'].id, 'pricelist_id': shop['pricelist'].id,
            'session_id': shop['session'].id, 'employee_id': shop['employee'].id,
            'line_ids': [(0, 0, {'product_id': self.product.id, 'qty': 1, 'price_unit': 100.0})],
        }, **extra)


@tagged('-at_install', 'post_install')
class TestMultiCompany(MultiCompanyCommon, common.TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_companies()
        cls.order_a = cls.env['pos.lite.order'].create(cls._vals(cls, cls.company_a, cls.shop_a))
        cls.order_b = cls.env['pos.lite.order'].create(cls._vals(cls, cls.company_b, cls.shop_b))
        cls.user_a = new_test_user(
            cls.env, 'pos_mc_user_a', groups='pos_lite.group_pos_lite_user',
            company_id=cls.company_a.id, company_ids=[(6, 0, cls.company_a.ids)])
        cls.manager_a = new_test_user(
            cls.env, 'pos_mc_manager_a', groups='pos_lite.group_pos_lite_manager',
            company_id=cls.company_a.id, company_ids=[(6, 0, cls.company_a.ids)])

    def test_users_and_managers_see_only_their_companies(self):
        records = {
            'pos.lite.order': (self.order_a, self.order_b),
            'pos.lite.order.line': (self.order_a.line_ids, self.order_b.line_ids),
            'pos.lite.config': (self.shop_a['config'], self.shop_b['config']),
            'pos.lite.session': (self.shop_a['session'], self.shop_b['session']),
        }
        for user in (self.user_a, self.manager_a):
            for model, (mine, other) in records.items():
                found = self.env[model].with_user(user).with_context(
                    allowed_company_ids=self.company_a.ids).search(
                        [('id', 'in', (mine | other).ids)])
                self.assertEqual(found, mine, '%s %s' % (user.login, model))
        with self.assertRaises(AccessError):
            self.order_b.with_user(self.manager_a).with_context(
                allowed_company_ids=self.company_a.ids).write({'note': 'x'})

    def test_payments_are_isolated(self):
        payments = self.env['pos.lite.payment'].create([
            {'order_id': order.id, 'amount': 1.0} for order in (self.order_a, self.order_b)])
        found = self.env['pos.lite.payment'].with_user(self.manager_a).with_context(
            allowed_company_ids=self.company_a.ids).search([('id', 'in', payments.ids)])
        self.assertEqual(found, payments[0])

    def test_records_cannot_mix_companies(self):
        for field, value in (('warehouse_id', self.shop_b['warehouse'].id),
                             ('pricelist_id', self.shop_b['pricelist'].id),
                             ('session_id', self.shop_b['session'].id),
                             ('employee_id', self.shop_b['employee'].id)):
            with self.assertRaises(UserError, msg=field), self.env.cr.savepoint():
                self.env['pos.lite.order'].create(
                    self._vals(self.company_a, self.shop_a, **{field: value}))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.shop_a['config'].journal_id = self.shop_b['journal']
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.shop_a['session'].config_id = self.shop_b['config']

    def test_order_of_the_other_company_posts_its_own_documents(self):
        """Company A is selected while an order of company B is processed."""
        order = self.order_b.with_context(
            allowed_company_ids=[self.company_a.id, self.company_b.id])
        self.assertEqual(order.env.company, self.company_a)
        order.action_quick_pay_and_process()
        self.assertEqual(order.state, 'done')
        self.assertEqual(order.invoice_id.company_id, self.company_b)
        self.assertEqual(order.invoice_id.journal_id.company_id, self.company_b)
        self.assertEqual(
            order.invoice_id.line_ids.account_id.company_id, self.company_b)

    def test_each_company_can_have_its_own_numbering(self):
        self.env['ir.sequence'].create({
            'name': 'POS B', 'code': 'pos.lite.order', 'prefix': 'MCB',
            'padding': 4, 'company_id': self.company_b.id})
        order = self.env['pos.lite.order'].create(self._vals(self.company_b, self.shop_b))
        self.assertTrue(order.name.startswith('MCB'), order.name)
        order_a = self.env['pos.lite.order'].create(self._vals(self.company_a, self.shop_a))
        self.assertFalse(order_a.name.startswith('MCB'), order_a.name)

    def test_cost_follows_the_company(self):
        self.product.with_company(self.company_a).standard_price = 60.0
        self.product.with_company(self.company_b).standard_price = 80.0
        for company, shop, cost in ((self.company_a, self.shop_a, 60.0),
                                    (self.company_b, self.shop_b, 80.0)):
            order = self.env['pos.lite.order'].create(self._vals(company, shop))
            self.assertAlmostEqual(order.line_ids.standard_cost_price, cost)

    def test_receipt_header_is_the_issuing_company(self):
        self.order_b.action_quick_pay_and_process()
        report = self.env['report.pos_lite.report_pos_lite_invoice']
        values = report._get_report_values(self.order_b.ids)
        seller = values['pos_seller_map'][self.order_b.invoice_id.id]
        self.assertEqual(seller['name'], self.company_b.name)
        self.assertEqual(seller['vat'], '0000000000002')
        self.shop_b['config'].write({'vat_number': '0000000000099', 'branch_number': '00002'})
        seller = report._get_report_values(self.order_b.ids)['pos_seller_map'][
            self.order_b.invoice_id.id]
        self.assertEqual((seller['vat'], seller['branch']), ('0000000000099', '(สาขาที่ 2)'))
        html = self.env['ir.actions.report']._render_qweb_html(
            'pos_lite.report_pos_lite_invoice', self.order_b.ids)[0].decode()
        self.assertIn(self.company_b.name, html)
        self.assertNotIn('โมเก้น', html)


@tagged('-at_install', 'post_install')
class TestMultiCompanyTerminal(MultiCompanyCommon, common.HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_companies()
        both = [(6, 0, [cls.company_a.id, cls.company_b.id])]
        cls.cashier = new_test_user(
            cls.env, 'pos_mc_cashier', password='pos_mc_cashier_1',
            groups='pos_lite.group_pos_lite_user',
            company_id=cls.company_a.id, company_ids=both)
        cls.outsider = new_test_user(
            cls.env, 'pos_mc_outsider', password='pos_mc_outsider_1',
            groups='pos_lite.group_pos_lite_user',
            company_id=cls.company_a.id, company_ids=[(6, 0, cls.company_a.ids)])
        taxes = cls.env['account.tax'].create([{
            'name': 'MC VAT %s' % company.id, 'amount': 7.0, 'type_tax_use': 'sale',
            'company_id': company.id, 'country_id': company.account_fiscal_country_id.id
            or cls.env.ref('base.th').id,
            'tax_group_id': cls.env['account.tax.group'].create({
                'name': 'MC %s' % company.id, 'company_id': company.id}).id,
        } for company in (cls.company_a, cls.company_b)])
        cls.product.taxes_id = taxes
        cls.private_a = cls.env['product.product'].create({
            'name': 'MC Only A', 'type': 'service', 'sale_ok': True, 'can_be_pos': True,
            'company_id': cls.company_a.id, 'taxes_id': [(5, 0, 0)]})

    def _call(self, route, **params):
        response = self.url_open(
            '/pos_lite/api/%s' % route,
            data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': params}),
            headers={'Content-Type': 'application/json'}, timeout=120)
        return response.json()['result']

    def test_terminal_serves_the_company_of_its_session(self):
        # the cashier's selected company is A, the terminal belongs to B
        self.authenticate('pos_mc_cashier', 'pos_mc_cashier_1')
        shop = self.shop_b
        info = self._call('session_info', session_id=shop['session'].id)
        self.assertEqual(info['session_name'], shop['session'].name)
        products = self._call('products', session_id=shop['session'].id)['products']
        by_id = {p['id']: p for p in products}
        self.assertIn(self.product.id, by_id)
        self.assertNotIn(self.private_a.id, by_id)
        self.assertEqual(by_id[self.product.id]['tax_rate'], 7.0)
        result = self._call(
            'create_order', session_id=shop['session'].id,
            employee_id=shop['employee'].id, channel='walkin',
            line_ids=[{'product_id': self.product.id, 'qty': 1, 'price_unit': 100.0}])
        self.assertTrue(result['success'], result.get('error'))
        order = self.env['pos.lite.order'].browse(result['order_id'])
        self.assertEqual(order.company_id, self.company_b)
        self.assertEqual(order.invoice_id.company_id, self.company_b)
        self.assertAlmostEqual(order.invoice_id.amount_total, 107.0)
        detail = self._call('order_detail', session_id=shop['session'].id, order_id=order.id)
        self.assertTrue(detail['success'], detail.get('error'))
        listed = self._call('orders_for_return', session_id=shop['session'].id)['orders']
        self.assertIn(order.id, [o['id'] for o in listed])
        # the terminal of company A neither lists nor opens it
        a = self.shop_a['session'].id
        self.assertNotIn(order.id, [o['id'] for o in self._call(
            'orders_for_return', session_id=a)['orders']])
        self.assertFalse(self._call('order_detail', session_id=a, order_id=order.id)['success'])

    def test_terminal_is_for_pos_lite_users_only(self):
        new_test_user(
            self.env, 'pos_mc_staff', password='pos_mc_staff_1', groups='base.group_user',
            company_id=self.company_a.id, company_ids=[(6, 0, self.company_a.ids)])
        self.authenticate('pos_mc_staff', 'pos_mc_staff_1')
        session = self.shop_a['session'].id
        counts = [self.env[model].search_count([])
                  for model in ('res.partner', 'pos.lite.order')]
        routes = ('session_info', 'warehouses', 'states', 'products', 'create_order',
                  'create_customer', 'customer_search', 'order_detail',
                  'orders_for_return', 'create_return', 'product_search')
        for route in routes:
            for params in ({}, {'session_id': session}):
                result = self._call(
                    route, term='MC', name='MC Sneaky', order_id=1, original_order_id=1,
                    lines=[{'product_id': self.product.id, 'qty': 1}],
                    line_ids=[{'product_id': self.product.id, 'qty': 1, 'price_unit': 1.0}],
                    **params)
                self.assertFalse(result['success'], route)
                self.assertIn('POS Lite', result['error'], route)
        self.assertEqual(self.url_open('/pos_lite/ui', timeout=60).status_code, 403)
        self.assertEqual(counts, [self.env[model].search_count([])
                                  for model in ('res.partner', 'pos.lite.order')])

    def test_terminal_opens_for_a_pos_lite_user(self):
        self.authenticate('pos_mc_cashier', 'pos_mc_cashier_1')
        self.assertEqual(self.url_open('/pos_lite/ui', timeout=60).status_code, 200)
        self.assertTrue(self._call('states')['success'])

    def test_terminal_refuses_a_company_the_user_does_not_have(self):
        self.authenticate('pos_mc_outsider', 'pos_mc_outsider_1')
        session = self.shop_b['session'].id
        for route in ('session_info', 'products', 'orders_for_return', 'customer_search'):
            result = self._call(route, session_id=session, term='MC')
            self.assertFalse(result['success'], route)
