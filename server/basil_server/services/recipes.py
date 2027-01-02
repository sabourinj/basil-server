"""Recipes. Port of grocy's RecipesService."""

from __future__ import annotations

import math

from ..db import uniqid
from ..errors import GrocyError
from . import recipe_steps, recipe_text_ingredients
from .common import today
from .stock import TRANSACTION_TYPE_CONSUME, TRANSACTION_TYPE_SELF_PRODUCTION, StockService

RECIPE_TYPE_MEALPLAN_SHADOW = 'mealplan-shadow'


def whole_purchase_units(db, product, amount: float) -> float:
	"""[amount] of the stock unit, rounded up to a whole number of what's bought: 0.4 of a loaf is a loaf,
	250 g of flour bought in 1 kg bags is 1000 g. Shopping list amounts are in the stock unit."""
	factor = 1.0
	if product.get('qu_id_purchase') and product['qu_id_purchase'] != product['qu_id_stock']:
		conv = db.one('SELECT factor FROM cache__quantity_unit_conversions_resolved WHERE product_id = ? AND from_qu_id = ? AND to_qu_id = ?',
			[product['id'], product['qu_id_stock'], product['qu_id_purchase']])
		if conv and conv['factor'] and float(conv['factor']) > 0:
			factor = float(conv['factor'])
	return round(math.ceil(round(amount * factor, 6)) / factor, 6)


class RecipesService:
	def __init__(self, ctx):
		self.ctx = ctx
		self.db = ctx.db

	def _require(self, recipe_id):
		if self.db.get('recipes', recipe_id) is None:
			raise GrocyError('Recipe does not exist')

	def add_not_fulfilled_products_to_shopping_list(self, recipe_id, excluded_product_ids=None):
		db = self.db
		recipe = db.get('recipes', recipe_id)
		if recipe is None:
			raise GrocyError('Recipe does not exist')
		excluded = {int(x) for x in (excluded_product_ids or [])}
		for pos in db.query('SELECT * FROM recipes_pos_resolved WHERE recipe_id = ?', [recipe_id]):
			if pos['product_id'] in excluded:
				continue
			product = db.get('products', pos['product_id'])
			missing = float(pos['missing_amount'] or 0)
			to_order = round(missing - float(pos['amount_on_shopping_list'] or 0), 2)
			qu_id = product['qu_id_purchase']
			if recipe.get('not_check_shoppinglist') == 1:
				to_order = round(missing, 2)

			# "Only check if any amount is in stock" is missing one of the stock unit when there's none,
			# whatever the servings (migration 9031), so there's nothing to convert, unlike grocy

			if to_order > 0:
				to_order = whole_purchase_units(db, product, to_order)
				existing = db.one('SELECT * FROM shopping_list WHERE product_id = ?', [pos['product_id']])
				if existing:
					db.update('shopping_list', existing['id'], {'amount': (existing['amount'] or 0) + to_order})
				else:
					db.insert('shopping_list', {'product_id': pos['product_id'], 'amount': to_order, 'qu_id': qu_id})

	def consume_recipe(self, recipe_id):
		self._require(recipe_id)
		db = self.db
		stock = StockService(self.ctx)
		transaction_id = uniqid()

		with db.transaction():
			for pos in db.query('SELECT * FROM recipes_pos_resolved WHERE recipe_id = ?', [recipe_id]):
				stock_amount = float(pos['stock_amount'] or 0)
				if pos.get('only_check_single_unit_in_stock') == 0 and stock_amount > 0:
					amount = float(pos['recipe_amount'] or 0)
					if 0 < stock_amount < amount:
						amount = stock_amount
					stock.consume_product(pos['product_id'], amount, False, TRANSACTION_TYPE_CONSUME, 'default', recipe_id,
						None, transaction_id, True, True)

		recipe = db.get('recipes', recipe_id)
		product_id = recipe.get('product_id')
		amount = recipe.get('desired_servings')
		if recipe.get('type') == RECIPE_TYPE_MEALPLAN_SHADOW:
			# Use "Produces product" of the original recipe
			entry = db.get('meal_plan', recipe['name'].split('#')[1])
			recipe = db.get('recipes', entry['recipe_id'])
			product_id = recipe.get('product_id')
			amount = entry.get('recipe_servings')

		if product_id:
			product = db.get('products', product_id)
			resolved = db.one('SELECT * FROM recipes_resolved WHERE recipe_id = ?', [recipe_id]) or {}
			stock.add_product(product_id, amount, None, TRANSACTION_TYPE_SELF_PRODUCTION, today(),
				resolved.get('costs_per_serving'), None, None, None, product.get('default_stock_label_type') or 0, True,
				recipe['name'])

	def copy_recipe(self, recipe_id) -> int:
		self._require(recipe_id)
		db = self.db
		name = 'Copy of ' + db.get('recipes', recipe_id)['name']
		cur = db.execute('''INSERT INTO recipes (name, description, picture_file_name, base_servings, desired_servings, not_check_shoppinglist, type, product_id)
			SELECT ?, description, picture_file_name, base_servings, desired_servings, not_check_shoppinglist, type, product_id
			FROM recipes WHERE id = ?''', [name, recipe_id])
		new_id = cur.lastrowid
		db.note_origin('recipes', new_id)
		p = {'new': new_id, 'old': recipe_id}
		db.execute('''INSERT INTO recipes_pos (recipe_id, product_id, amount, note, qu_id, only_check_single_unit_in_stock, ingredient_group, not_check_stock_fulfillment, variable_amount, price_factor)
			SELECT :new, product_id, amount, note, qu_id, only_check_single_unit_in_stock, ingredient_group, not_check_stock_fulfillment, variable_amount, price_factor
			FROM recipes_pos WHERE recipe_id = :old''', p)
		db.execute('''INSERT INTO recipes_nestings (recipe_id, includes_recipe_id, servings)
			SELECT :new, includes_recipe_id, servings FROM recipes_nestings WHERE recipe_id = :old''', p)
		recipe_steps.copy(db, recipe_id, new_id)
		recipe_text_ingredients.copy(db, recipe_id, new_id)
		db.execute('''INSERT INTO userfield_values (field_id, object_id, value)
			SELECT id, :new, value FROM userfield_values_resolved WHERE entity = 'recipes' AND object_id = :old''', p)
		return new_id
