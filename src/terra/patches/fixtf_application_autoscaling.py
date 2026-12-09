"""
APPLICATION_AUTOSCALING Resource Handlers - Optimized with __getattr__

This file contains ONLY APPLICATION_AUTOSCALING resources with custom transformation logic.
All other resources automatically use the default handler via __getattr__.

Original: 0 functions
Optimized: 0 functions + __getattr__
Reduction: 0% less code
"""

import logging
from terra.terraform import fixtf
from terra.core import common
from .base_handler import BaseResourceHandler

log = logging.getLogger('terra')


# ============================================================================
# Magic method for backward compatibility with getattr()
# ============================================================================

def __getattr__(name):
	"""
	Dynamically provide default handler for resources without custom logic.
	
	This allows getattr(module, "aws_resource") to work even if the
	function doesn't exist, by returning the default handler.
	
	All APPLICATION_AUTOSCALING resources automatically use this.
	"""
	if name.startswith("aws_"):
		return BaseResourceHandler.default_handler
	raise AttributeError(f"module 'fixtf_application_autoscaling' has no attribute '{name}'")


log.debug(f"APPLICATION_AUTOSCALING handlers: __getattr__ for all 0 resources")