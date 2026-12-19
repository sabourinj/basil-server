class GrocyError(Exception):
	"""An error grocy reports as {"error_message": ...}, by default with status 400."""

	def __init__(self, message: str, status: int = 400):
		super().__init__(message)
		self.message = message
		self.status = status


class PermissionMissing(GrocyError):
	def __init__(self, permission: str):
		super().__init__('Permission missing: ' + permission, 403)


class NotFound(GrocyError):
	def __init__(self, message: str = 'Not found'):
		super().__init__(message, 404)
