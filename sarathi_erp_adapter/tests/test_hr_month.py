# SPDX-License-Identifier: GPL-3.0-only
"""One month of HR and payroll at a client who bought Frappe HR only (P9-06), done by the people who would do it.

It fails when the block in hr_only.py stops something that HR needs. Every step runs as a person with that person's own roles;
Administrator only creates the accounts."""

import unittest

import frappe
from frappe.utils import add_days, add_months, flt, get_first_day, get_last_day, today

from sarathi_erp_adapter import hr_only
from sarathi_erp_adapter.tests.test_hr_only import OnPlan, person

HR_USER, HR_MANAGER = "p906.hr@example.com", "p906.hr.manager@example.com"
WORKER, APPROVER = "p906.worker@example.com", "p906.approver@example.com"


@unittest.skipUnless("hrms" in frappe.get_installed_apps(), "needs a site with HRMS")
class TestAnHrAndPayrollMonth(OnPlan):
	def setUp(self):
		super().setUp()
		person(HR_USER, "HR User")
		person(HR_MANAGER, "HR User", "HR Manager")
		person(WORKER, "Employee")
		person(APPROVER, "Employee", "Leave Approver", "Expense Approver")
		self.company = frappe.get_all("Company", pluck="name", order_by="creation")[0]
		self.first = get_first_day(add_months(today(), -1))
		self.last = get_last_day(self.first)
		self.plan("hr")
		self.assertTrue(hr_only.blocked_doctypes())

	def new(self, doctype, submit=False, **values):
		doc = frappe.get_doc({"doctype": doctype, **values}).insert()
		if submit:
			doc.submit()
		return doc

	def account(self, name, parent_type, **values):
		root = {"Expense": "Indirect Expenses", "Liability": "Current Liabilities", "Asset": "Current Assets"}
		parent = frappe.db.get_value(
			"Account", {"company": self.company, "account_name": root[parent_type], "is_group": 1}
		)
		found = frappe.db.exists("Account", {"company": self.company, "account_name": name})
		return (
			found
			or self.new(
				"Account", account_name=name, parent_account=parent, company=self.company, **values
			).name
		)

	def employee(self, first_name, user, **values):
		return self.new(
			"Employee",
			first_name=first_name,
			user_id=user,
			create_user_permission=0,
			company=self.company,
			gender="Other",
			date_of_birth="1990-05-08",
			date_of_joining=add_months(self.first, -12),
			status="Active",
			holiday_list=self.holidays,
			**values,
		).name

	def test_the_month(self):
		# the accounts, once, by the person who keeps the books of payroll
		frappe.set_user(person("p906.books@example.com", "Accounts Manager", "Accounts User", "HR Manager"))
		payable = self.account("P906 Payroll Payable", "Liability", account_type="Payable")
		claims = self.account("P906 Claims Payable", "Liability", account_type="Payable")
		salaries = self.account("P906 Salaries", "Expense")
		travel = self.account("P906 Travel", "Expense")
		tax = self.account("P906 Professional Tax", "Liability")
		cost_center = frappe.db.get_value("Cost Center", {"company": self.company, "is_group": 0})

		# HR sets the company up
		frappe.set_user(HR_MANAGER)
		self.holidays = self.new(
			"Holiday List",
			holiday_list_name="P906 Holidays",
			from_date=add_months(self.first, -12),
			to_date=add_months(self.last, 12),
			holidays=[{"holiday_date": add_days(self.first, 20), "description": "A holiday"}],
		).name
		self.new(
			"Holiday List Assignment",
			submit=True,
			applicable_for="Company",
			assigned_to=self.company,
			holiday_list=self.holidays,
			from_date=add_months(self.first, -12),
		)
		leave_type = self.new("Leave Type", leave_type_name="P906 Casual").name
		self.new(
			"Expense Claim Type",
			expense_type="P906 Travel",
			accounts=[{"company": self.company, "default_account": travel}],
		)

		def component(name, abbr, kind, account):
			return self.new(
				"Salary Component",
				salary_component=name,
				salary_component_abbr=abbr,
				type=kind,
				accounts=[{"company": self.company, "account": account}],
			).name

		basic = component("P906 Basic", "P9B", "Earning", salaries)
		ptax = component("P906 Professional Tax", "P9T", "Deduction", tax)
		structure = self.new(
			"Salary Structure",
			submit=True,
			name="P906 Monthly",
			company=self.company,
			payroll_frequency="Monthly",
			currency="INR",
			earnings=[
				{"salary_component": basic, "abbr": "P9B", "amount_based_on_formula": 1, "formula": "base"}
			],
			deductions=[{"salary_component": ptax, "abbr": "P9T", "amount": 200}],
		).name

		# the HR person takes on the staff and keeps attendance
		frappe.set_user(HR_USER)
		boss = self.employee("P906 Boss", APPROVER)
		worker = self.employee(
			"P906 Worker", WORKER, leave_approver=APPROVER, expense_approver=APPROVER, reports_to=boss
		)
		day = self.first
		while day <= self.last:
			if day not in (add_days(self.first, 20), add_days(self.first, 9)):
				self.new(
					"Attendance",
					submit=True,
					employee=worker,
					attendance_date=day,
					status="Present",
					company=self.company,
				)
			day = add_days(day, 1)
		self.new(
			"Leave Allocation",
			submit=True,
			employee=worker,
			leave_type=leave_type,
			from_date=add_months(self.first, -1),
			to_date=add_months(self.last, 1),
			new_leaves_allocated=6,
		)

		# the worker asks, the approver answers
		frappe.set_user(WORKER)
		leave = self.new(
			"Leave Application",
			employee=worker,
			leave_type=leave_type,
			from_date=add_days(self.first, 9),
			to_date=add_days(self.first, 9),
			leave_approver=APPROVER,
			company=self.company,
			posting_date=self.first,
		)
		claim = self.new(
			"Expense Claim",
			employee=worker,
			company=self.company,
			expense_approver=APPROVER,
			payable_account=claims,
			cost_center=cost_center,
			posting_date=self.last,
			expenses=[
				{
					"expense_type": "P906 Travel",
					"expense_date": self.last,
					"amount": 750,
					"sanctioned_amount": 750,
					"cost_center": cost_center,
				}
			],
		)
		frappe.set_user(APPROVER)
		leave = frappe.get_doc("Leave Application", leave.name)
		leave.status = "Approved"
		leave.submit()
		claim = frappe.get_doc("Expense Claim", claim.name)
		claim.approval_status = "Approved"
		claim.submit()
		self.assertEqual(self.balance("Expense Claim", claim.name), (750, 750))

		# payroll
		frappe.set_user(HR_MANAGER)
		self.new(
			"Salary Structure Assignment",
			submit=True,
			employee=worker,
			salary_structure=structure,
			from_date=self.first,
			base=31000,
			company=self.company,
			currency="INR",
			payroll_payable_account=payable,
		)
		run = frappe.new_doc("Payroll Entry")
		run.update(
			{
				"company": self.company,
				"posting_date": self.last,
				"payroll_frequency": "Monthly",
				"start_date": self.first,
				"end_date": self.last,
				"currency": "INR",
				"exchange_rate": 1,
				"payroll_payable_account": payable,
				"cost_center": cost_center,
			}
		)
		run.fill_employee_details()
		self.assertEqual([e.employee for e in run.employees], [worker])
		run.insert()
		run.submit()
		slip = frappe.get_doc("Salary Slip", {"payroll_entry": run.name, "employee": worker})
		self.assertEqual((slip.gross_pay, slip.total_deduction, slip.net_pay), (31000, 200, 30800))
		run.reload()
		run.submit_salary_slips()
		slip.reload()
		self.assertEqual(slip.docstatus, 1)
		self.assertTrue(slip.journal_entry)
		self.assertEqual(self.balance("Journal Entry", slip.journal_entry), (31000, 31000))

		# the worker reads and prints their own slip
		frappe.set_user(WORKER)
		self.assertEqual(frappe.get_list("Salary Slip", pluck="name"), [slip.name])
		self.assertIn("P906 Worker", frappe.get_print("Salary Slip", slip.name))
		pdf = frappe.get_print("Salary Slip", slip.name, as_pdf=True)
		self.assertTrue(pdf.startswith(b"%PDF"))

		# somebody leaves
		frappe.set_user(HR_MANAGER)
		leaver = frappe.get_doc("Employee", worker)
		leaver.relieving_date = today()
		leaver.save()
		final = frappe.new_doc("Full and Final Statement")
		final.update({"employee": worker, "company": self.company, "transaction_date": today()})
		final.insert()
		for row in [*final.payables, *final.receivables]:
			row.status = "Settled"
			row.account = row.account or salaries
		final.payables[0].amount = 500
		final.save()
		entry = final.create_journal_entry()
		self.assertEqual(sum(flt(a.debit_in_account_currency) for a in entry.accounts), 500)

	def balance(self, voucher_type, name):
		rows = frappe.get_all(
			"GL Entry", {"voucher_type": voucher_type, "voucher_no": name}, ["debit", "credit"]
		)
		return sum(r.debit for r in rows), sum(r.credit for r in rows)
