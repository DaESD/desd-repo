from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math
import uuid
from typing import Any # Allows functions to accept different types of process variables

# Camunda SDK imports for connecting to the cluster,
# receiving jobs, registering workers and publishing messages
from camunda_orchestration_sdk import (
    CamundaAsyncClient,
    ConnectedJobContext,
    MessagePublicationRequest,
    MessagePublicationRequestVariables,
    WorkerConfig,
)


# Checks whether a field contains a value
# Used during validation to identify missing mandatory fields
def has_value(value: Any) -> bool:

    # None indicates that no value has been provided
    if value is None:
        return False

    # Remove whitespace to prevent empty strings from passing validation
    if isinstance(value, str):
        return bool(value.strip())

    # Check that lists and dictionaries contain at least one value
    if isinstance(value, (list, dict)):
        return bool(value)

    # Other values such as numbers and booleans are accepted
    return True


# Converts dates received from Camunda into Python date objects
# This allows dates to be compared when checking seasonal availability
def parse_date(value: Any) -> date | None:

    # Extract the date if the value contains both a date and time
    if isinstance(value, datetime):
        return value.date()

    # Return the value directly if it is already a date
    if isinstance(value, date):
        return value

    # Camunda normally provides dates as strings
    if isinstance(value, str):

        try:
            # Convert the ISO formatted string into a Python date
            # Replace Z to support UTC formatted timestamps
            return datetime.fromisoformat(
                value.replace('Z', '+00:00')
            ).date()

        except ValueError:
            # Return None if the date cannot be converted
            return None

    return None


# Checks that quantities and retry counts are valid whole numbers
# Prevents negative values and decimal stock quantities
def parse_quantity(value: Any) -> int:

    # Python treats booleans as numbers, so reject them explicitly
    if isinstance(value, bool):
        raise ValueError('Quantity must be a whole number.')

    try:
        # Convert the value into a decimal for numerical validation
        quantity = Decimal(str(value))

    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('Quantity must be a valid number.')

    # Reject infinite, negative or fractional quantities
    if (
        not quantity.is_finite()
        or quantity < 0
        or quantity != quantity.to_integral_value()
    ):
        raise ValueError(
            'Quantity must be a non-negative whole number.'
        )

    # Return the validated quantity as an integer
    return int(quantity)


# Retrieves the product record stored in the Camunda process variables
def get_product_record(
    variables: dict[str, Any]
) -> dict[str, Any]:

    record = variables.get('productRecord')

    # Check that a product record has been created before updating it
    if not isinstance(record, dict):
        raise ValueError('Product record could not be found.')

    # Return a copy to avoid directly modifying the original dictionary
    return record.copy()


# Shared function for updating the availability of a product
# Reduces repeated code across the inventory management workers
def update_availability(record, available, reason, visible):

    # Availability determines whether customers can order the product
    # Visibility determines whether it is displayed in the marketplace
    updates = {
        'availabilityStatus': (
            'Available' if available else 'Unavailable'
        ),
        'available': available,
        'unavailableReason': reason,
        'visibleInStore': visible,
    }

    # Update the existing product record with the new status
    record.update(updates)

    # Return both the updated record and individual process variables
    # Individual variables can be accessed by later BPMN tasks
    return {
        'productRecord': record,
        **updates
    }


# Service task 1 - Validate mandatory fields and numeric constraints
async def validate_product_information(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product information submitted through the producer form
    variables = job.variables.to_dict()

    # Store validation errors so they can be returned to the producer
    errors = []

    # These fields are required before a product can be accepted
    required_fields = [
        'product_name',
        'price',
        'weight',
        'product_category',
        'product_description',
        'quantity',
        'start_date',
        'end_date',
        'allergies',
        'farm_origin',
    ]

    # Check each mandatory field using the has_value function
    for field in required_fields:

        if not has_value(variables.get(field)):
            errors.append(
                f'Missing mandatory field: {field}'
            )

    # Price and weight must both contain positive numerical values
    # Checking them together avoids repeating the same validation logic
    for field in ('price', 'weight'):

        try:
            value = float(variables.get(field))

            # Reject booleans, infinite values and numbers below or equal to zero
            if (
                isinstance(variables.get(field), bool)
                or not math.isfinite(value)
                or value <= 0
            ):
                errors.append(
                    f'{field.capitalize()} must be greater than zero and finite.'
                )

        except (TypeError, ValueError, OverflowError):

            # Avoid adding another error if the field is already missing
            if has_value(variables.get(field)):
                errors.append(
                    f'{field.capitalize()} must be a valid number.'
                )

    # Check that the initial stock quantity is a whole number of at least one
    try:

        if parse_quantity(variables.get('quantity')) < 1:
            errors.append('Quantity must be at least 1.')

    except ValueError:

        if has_value(variables.get('quantity')):
            errors.append(
                'Quantity must be a whole number of at least 1.'
            )

    # The category must match one of the options available on the producer form
    category = variables.get('product_category')

    valid_categories = [
        'vegetable',
        'fruit',
        'Grocery'
    ]

    if has_value(category) and category not in valid_categories:
        errors.append('Invalid product category.')

    # Convert the seasonal dates into Python date objects
    start = parse_date(variables.get('start_date'))
    end = parse_date(variables.get('end_date'))

    # Check whether the submitted dates are valid
    if has_value(variables.get('start_date')) and start is None:
        errors.append('Invalid availability start date.')

    if has_value(variables.get('end_date')) and end is None:
        errors.append('Invalid availability end date.')

    # The seasonal period cannot end before it begins
    if start and end and end < start:
        errors.append(
            'Availability end date cannot be before start date.'
        )

    # Retrieve the allergens selected by the producer
    allergies = variables.get('allergies') or []

    # Convert a single allergen into a list for consistent processing
    if isinstance(allergies, str):
        allergies = [allergies]

    # Additional allergen information is required when Other is selected
    if (
        'Other' in allergies
        and not has_value(variables.get('otherallergen'))
    ):
        errors.append(
            'Please specify the other allergen.'
        )

    # Check whether the producer has claimed organic certification
    claimed = variables.get('organic_check') is True

    # A certificate number is only required for organic products
    if (
        claimed
        and not has_value(variables.get('certificate_number'))
    ):
        errors.append(
            'Organic certificate number is required.'
        )

    # Validation only passes when no errors have been found
    passed = not errors

    # Display the result in the terminal to support testing
    job.log.info(
        f'Product validation completed. Passed: {passed}'
    )

    # Display individual errors when validation fails
    if errors:
        job.log.warning(
            f'Validation errors: {errors}'
        )

    # Return the validation results to the Camunda process
    # validationPassed determines which route the next gateway follows
    # Certification starts as false until verification has taken place
    return {
        'validationPassed': passed,
        'validationErrors': errors,
        'certificationClaimed': claimed,
        'certificationValid': False,

        # Reuse an existing identifier where possible
        'productId': (
            variables.get('productId')
            or variables.get('itemId')
            or str(uuid.uuid4())
        ),

        # Provide the variable name expected by the verification process
        'certificateNumber': (
            variables.get('certificate_number') or ''
        ),
    }


# Supporting worker for submitting the product listing
# Transfers product information from the producer to the marketplace process
async def submit_product_listing(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the information entered through the producer form
    variables = job.variables.to_dict()

    # Generate a unique identifier if the product does not already have one
    item_id = variables.get('itemId') or str(uuid.uuid4())

    # Include the identifier in the message variables
    variables['itemId'] = item_id

    # Publish a message to the marketplace process
    # The message name must match the receiving event in the BPMN
    await job.client.publish_message(
        data=MessagePublicationRequest(
            name='Message_3sau35u',

            # The correlation key identifies the relevant product
            correlation_key=item_id,

            # Convert the dictionary into the format required by Camunda
            variables=MessagePublicationRequestVariables.from_dict(
                variables
            ),

            # Keep the message available for 60 seconds
            time_to_live=60000,
        )
    )

    # Confirm that the message has been submitted
    job.log.info(
        f'Product listing request sent to Marketplace System. Item ID: {item_id}'
    )

    # Store the item ID in the producer process for later correlation
    return {
        'itemId': item_id
    }


# Supporting worker for submitting product acceptance
# Passes accepted product information to the receiving BPMN event
async def submit_product_acceptance(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product information from the current process
    variables = job.variables.to_dict()

    # Generate an acceptance ID if one has not already been created
    acceptance_id = (
        variables.get('productAcceptance')
        or str(uuid.uuid4())
    )

    # Include the acceptance ID in the message payload
    variables['productAcceptance'] = acceptance_id

    # Publish the acceptance message using the corresponding BPMN message name
    await job.client.publish_message(
        data=MessagePublicationRequest(
            name='Message_27jc5td',

            # Match the message with the correct receiving event
            correlation_key=acceptance_id,

            # Pass the product information to the receiving process
            variables=MessagePublicationRequestVariables.from_dict(
                variables
            ),

            time_to_live=60000,
        )
    )

    job.log.info(
        f'Product acceptance message sent successfully. Acceptance ID: {acceptance_id}'
    )

    # Store the acceptance ID for message correlation
    return {
        'productAcceptance': acceptance_id
    }


# Service task 2 - Update organic status and add product record
async def update_product_record(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product information after it has been accepted
    variables = job.variables.to_dict()

    # Reuse the product or item ID to maintain consistency between processes
    product_id = (
        variables.get('productId')
        or variables.get('itemId')
        or str(uuid.uuid4())
    )

    # Only mark a product as organic if certification has been claimed
    # and the verification process or administrator has approved it
    # Both spellings are supported due to the existing BPMN variable mapping
    organic = variables.get('certificationClaimed') is True and (
        variables.get('certificationValid') is True
        or variables.get('ceritifcationValid') is True
        or variables.get('adminApproved') is True
    )

    # Convert the initial stock quantity into a validated integer
    quantity = parse_quantity(
        variables.get('quantity')
    )

    # Retrieve the start and end dates of the seasonal period
    start = parse_date(
        variables.get('start_date')
    )

    end = parse_date(
        variables.get('end_date')
    )

    # Retrieve the current date for the seasonal availability check
    today = date.today()

    # A product is in season when today's date falls within the selected period
    # Both the start and end dates are included in the comparison
    seasonal = (
        start is not None
        and end is not None
        and start <= today <= end
    )

    # Fields used to construct the product record
    fields = [
        'product_name',
        'price',
        'weight',
        'product_category',
        'product_description',
        'start_date',
        'end_date',
        'allergies',
        'farm_origin',
        'harvest_date',
        'bestbefore_date',
        'otherallergen'
    ]

    # Create a dictionary containing the submitted product information
    # Camunda process variables are used to simulate database storage
    record = {
        field: variables.get(field)
        for field in fields
    }

    # Add the generated identifier, stock quantity and organic status
    # The product remains unpublished until it reaches the publication task
    record.update(
        productId=product_id,
        quantity=quantity,
        remainingStock=quantity,
        organicStatus=organic,
        published=False,
        visibleInStore=False
    )

    # Display the results to confirm that the record has been created
    job.log.info(
        f'Product record created successfully: {product_id}'
    )

    job.log.info(
        f'Organic status: {organic}; Seasonal availability: {seasonal}'
    )

    # Return the product record and individual process variables
    # Quantity and seasonalValid are used by the availability gateway
    return {
        'productId': product_id,
        'productRecord': record,
        'organicStatus': organic,
        'quantity': quantity,
        'remainingStock': quantity,
        'seasonalValid': seasonal,

        # Convert dates into strings so they can be stored by Camunda
        'currentDate': today.isoformat(),
        'seasonalEndDate': end.isoformat() if end else None
    }


# Service task 3 - Set initial status to Available
async def set_product_available(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the current product information
    variables = job.variables.to_dict()

    # Access the product record created by the previous service task
    record = get_product_record(variables)

    # A product can only be available when stock is greater than zero
    # and the current date is within its seasonal availability period
    if (
        parse_quantity(variables.get('quantity')) <= 0
        or variables.get('seasonalValid') is not True
    ):
        raise ValueError(
            'Product does not meet the availability requirements.'
        )

    job.log.info(
        'Initial product status set to Available.'
    )

    # Update availability using the shared function
    # The product should not become visible until it has been published
    return update_availability(
        record,
        True,
        None,
        record.get('published') is True
    )


# Service task 4 - Set initial status to Unavailable
async def set_product_unavailable(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product information and existing record
    variables = job.variables.to_dict()

    record = get_product_record(variables)

    # Store the reasons why the product cannot currently be ordered
    reasons = []

    # A product with no remaining stock cannot be ordered
    if parse_quantity(variables.get('quantity')) == 0:
        reasons.append('Out of Stock')

    # Products outside their seasonal period must also be unavailable
    if variables.get('seasonalValid') is not True:
        reasons.append('Outside Seasonal Availability')

    # Prevent an available product from being incorrectly marked as unavailable
    if not reasons:
        raise ValueError(
            'Product does not meet the unavailable conditions.'
        )

    job.log.info(
        f'Initial product status set to Unavailable: {reasons}'
    )

    # Combine the reasons if more than one condition has been met
    # Availability is updated without changing the publication status
    return update_availability(
        record,
        False,
        ' and '.join(reasons),
        record.get('published') is True
    )


# Service task 5 - Publish product to store
async def publish_product(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product record after its initial availability has been set
    variables = job.variables.to_dict()

    record = get_product_record(variables)

    # Retrieve the availability status assigned by the previous worker
    status = variables.get('availabilityStatus')

    # Ensure that availability has been determined before publication
    if status not in ['Available', 'Unavailable']:
        raise ValueError(
            'Product availability status has not been set.'
        )

    # Publication and availability are treated as separate properties
    # A product can be published without being available to order
    updates = {
        'published': True,
        'publicationStatus': 'Published',

        # Preserve the original publication date if it already exists
        'publishedDate': (
            record.get('publishedDate')
            or date.today().isoformat()
        ),

        # Make the published product visible in the simulated marketplace
        'visibleInStore': True,

        # Preserve the availability status assigned earlier
        'availabilityStatus': status,
        'available': status == 'Available'
    }

    # Apply the publication changes to the product record
    record.update(updates)

    job.log.info(
        f'Product marked as published. Availability: {status}'
    )

    # Return the updated record and publication variables
    # This simulates publication without connecting to a marketplace interface
    return {
        'productRecord': record,
        **updates
    }


# Service task 6 - Verify organic certification
async def verify_organic_certificate(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the certificate information from the current process
    variables = job.variables.to_dict()

    # Support the variable names used by the form and verification process
    # Remove whitespace and convert the number to uppercase for comparison
    number = str(
        variables.get('certificateNumber')
        or variables.get('certificate_number')
        or ''
    ).strip().upper()

    # Fictional certificates used to simulate an external verification service
    # Two valid certificates and one expired certificate are provided for testing
    # These records do not represent real organic certifications
    certificates = {
        'ORG-TEST-001': '2099-12-31',
        'ORG-TEST-002': '2099-12-31',
        'ORG-TEST-003': '2020-12-31'
    }

    # Retrieve and convert the expiry date associated with the certificate
    # An unknown certificate number will return None
    expiry = parse_date(
        certificates.get(number)
    )

    # Certification remains invalid until the required checks have passed
    valid = False

    # Verification is only required when organic certification has been claimed
    # The default assumes the external verification task was reached correctly
    if variables.get('certificationClaimed', True) is not True:
        reason = 'Organic certification not claimed.'

    # Reject missing certificate numbers
    elif not number:
        reason = 'Certificate number is missing.'

    # Reject certificate numbers that do not exist in the test records
    elif expiry is None:
        reason = 'Certificate could not be found.'

    # A certificate is no longer valid once its expiry date has passed
    elif expiry < date.today():
        reason = 'Certificate has expired.'

    # The certificate has passed all simulated verification checks
    else:
        valid = True
        reason = 'Test certificate verified successfully.'

    # Display the result and reason to support testing
    job.log.info(
        f'Organic certification valid: {valid}. {reason}'
    )

    # certificationValid represents the actual verification outcome
    # verificationResult indicates that the service has returned a response
    # The verification mode identifies that test data has been used
    return {
        'certificationValid': valid,
        'verificationResult': True,
        'certificationVerificationReason': reason,
        'certificationVerificationMode': 'Simulated'
    }


# Service task 7 - Decrement inventory count by ordered amount
async def decrement_inventory(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product and order information
    variables = job.variables.to_dict()

    record = get_product_record(variables)

    # Retrieve the latest stock quantity from the process variables
    # Use the product record as a fallback if remainingStock is not present
    stock = parse_quantity(
        variables.get(
            'remainingStock',
            record.get('quantity')
        )
    )

    # Retrieve the quantity ordered by the customer
    ordered = parse_quantity(
        variables.get('orderedQuantity')
    )

    # Prevent invalid orders from reducing the inventory
    # The ordered quantity cannot exceed the available stock
    if ordered <= 0 or ordered > stock:
        raise ValueError(
            'Ordered quantity must be positive and cannot exceed stock.'
        )

    # Calculate the remaining inventory after the order
    remaining = stock - ordered

    # Update both stock fields to keep the product record consistent
    record.update(
        quantity=remaining,
        remainingStock=remaining
    )

    # Display the stock before and after the order for testing
    job.log.info(
        f'Previous stock: {stock}; Ordered: {ordered}; Remaining: {remaining}'
    )

    # Return the remaining stock for the next BPMN gateway
    # stockDepleted indicates whether the product has run out of stock
    return {
        'productRecord': record,
        'quantity': remaining,
        'remainingStock': remaining,
        'stockDepleted': remaining == 0,
        'currentDate': date.today().isoformat()
    }


# Service task 8 - Set status Unavailable (Out of Stock) and hide from store
async def mark_out_of_stock(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the current product record and inventory information
    variables = job.variables.to_dict()

    record = get_product_record(variables)

    # This task should only be reached when the remaining stock is zero
    # Checking the quantity prevents incorrect availability updates
    if parse_quantity(variables.get('remainingStock')) != 0:
        raise ValueError(
            'The product still has stock available.'
        )

    # Ensure that both stock fields reflect the depleted inventory
    record.update(
        quantity=0,
        remainingStock=0
    )

    job.log.info(
        'Product marked as out of stock.'
    )

    # Make the product unavailable and hide it from the simulated store
    # The published product record is retained for future replenishment
    return {
        **update_availability(
            record,
            False,
            'Out of Stock',
            False
        ),
        'quantity': 0,
        'remainingStock': 0,
        'stockDepleted': True
    }


# Service task 9 - Keep status as Unavailable (Out of Stock)
async def stay_out_of_stock(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product information after the replenishment decision
    variables = job.variables.to_dict()

    record = get_product_record(variables)

    # Check that no additional stock has been added
    # Products with stock should follow the relevant availability route
    if parse_quantity(variables.get('remainingStock')) != 0:
        raise ValueError(
            'The product has stock and cannot remain out of stock.'
        )

    # Maintain the current stock quantity of zero
    record.update(
        quantity=0,
        remainingStock=0
    )

    job.log.info(
        'Product remains unavailable and hidden.'
    )

    # Preserve the unavailable status until stock is replenished
    # The product record is not deleted from the process
    return {
        **update_availability(
            record,
            False,
            'Out of Stock',
            False
        ),
        'quantity': 0,
        'remainingStock': 0,
        'stockDepleted': True
    }


# Service task 10 - Reactivate status to Available and restore public listing
async def reactivate_product(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product information following replenishment
    variables = job.variables.to_dict()

    record = get_product_record(variables)

    # Retrieve the updated stock quantity
    stock = parse_quantity(
        variables.get('remainingStock')
    )

    # Retrieve the seasonal start date
    # Use the existing product record if the process variable is missing
    start = parse_date(
        variables.get(
            'start_date',
            record.get('start_date')
        )
    )

    # Retrieve the seasonal end date using the same approach
    end = parse_date(
        variables.get(
            'seasonalEndDate',
            record.get('end_date')
        )
    )

    # Retrieve the current date instead of relying on an older stored date
    today = date.today()

    # Both seasonal dates are required before availability can be checked
    if start is None or end is None:
        raise ValueError(
            'Seasonal availability dates are missing.'
        )

    # Replenishing stock alone is not enough to reactivate a product
    # The product must also be within its seasonal availability period
    if stock <= 0 or not start <= today <= end:
        raise ValueError(
            'Product cannot be reactivated without stock and valid seasonal dates.'
        )

    # Reactivation should only apply to a previously published product
    # New products must follow the original publication process
    if record.get('published') is not True:
        raise ValueError(
            'Product must already be published before reactivation.'
        )

    # Update the product record with the replenished stock quantity
    record.update(
        quantity=stock,
        remainingStock=stock
    )

    job.log.info(
        f'Product reactivated. Updated stock: {stock}'
    )

    # Restore availability and marketplace visibility
    # Clear the previous unavailable reason and stock depletion flag
    return {
        **update_availability(
            record,
            True,
            None,
            True
        ),
        'quantity': stock,
        'remainingStock': stock,
        'seasonalValid': True,
        'stockDepleted': False,
        'currentDate': today.isoformat()
    }


# Service task 11 - Set status to Unavailable (Season Expired)
async def mark_season_expired(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product record and its current stock quantity
    variables = job.variables.to_dict()

    record = get_product_record(variables)

    stock = parse_quantity(
        variables.get('remainingStock')
    )

    # Retrieve the seasonal start date
    start = parse_date(
        variables.get(
            'start_date',
            record.get('start_date')
        )
    )

    # Retrieve the seasonal end date
    end = parse_date(
        variables.get(
            'seasonalEndDate',
            record.get('end_date')
        )
    )

    # Retrieve the current date for an accurate seasonal comparison
    today = date.today()

    # Prevent availability updates if the required dates are missing
    if start is None or end is None:
        raise ValueError(
            'Seasonal availability dates are missing.'
        )

    # Store the reasons why the product is unavailable
    reasons = []

    # Check whether the seasonal availability period has ended
    if today > end:
        reasons.append('Season Expired')

    # Also handle products whose seasonal period has not started
    elif today < start:
        reasons.append('Season Not Started')

    # The product may also be unavailable due to depleted stock
    if stock == 0:
        reasons.append('Out of Stock')

    # Prevent an eligible product from being incorrectly marked as unavailable
    if not reasons:
        raise ValueError(
            'Product still meets availability requirements.'
        )

    # Preserve the current inventory quantity
    # Seasonal expiry does not automatically remove physical stock
    record.update(
        quantity=stock,
        remainingStock=stock
    )

    # Combine multiple reasons into a single descriptive string
    reason = ' and '.join(reasons)

    job.log.info(
        f'Product marked as unavailable: {reason}'
    )

    # Update availability and visibility while retaining the product record
    # Return the current seasonal and inventory information to Camunda
    return {
        **update_availability(
            record,
            False,
            reason,
            False
        ),
        'quantity': stock,
        'remainingStock': stock,
        'seasonalValid': start <= today <= end,
        'stockDepleted': stock == 0,
        'currentDate': today.isoformat()
    }


# Service task 12 - Connect to customer account
async def connect_customer_account(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the customer and order information from Camunda
    variables = job.variables.to_dict()

    # The customer ID identifies the account being accessed
    customer_id = variables.get('customerId')

    # Fictional accounts used to simulate a financial service
    # Different balances allow successful and unsuccessful cases to be tested
    # No real financial information or payment systems are accessed
    accounts = {
        'CUSTOMER-TEST-001': '100.00',
        'CUSTOMER-TEST-002': '5.00',
        'CUSTOMER-TEST-003': '0.00'
    }

    # Check whether the customer exists in the simulated account records
    if customer_id not in accounts:

        # Return an unsuccessful result instead of accessing an unknown account
        return {
            'accountConnected': False,
            'sufficientFunds': False,
            'paymentError': 'Customer account not found.',
            'paymentMode': 'Simulated'
        }

    try:
        # Convert the order total into a Decimal
        # This avoids floating-point inaccuracies when comparing money
        total = Decimal(
            str(variables.get('orderTotal'))
        )

    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('Invalid order total.')

    # Prevent invalid or negative order totals from being processed
    if not total.is_finite() or total <= 0:
        raise ValueError(
            'Order total must be greater than zero.'
        )

    # Compare the simulated account balance with the order total
    sufficient = Decimal(accounts[customer_id]) >= total

    job.log.info(
        f'Connected to test account. Sufficient funds: {sufficient}'
    )

    # Return the account connection and funds check results
    # This worker checks funds but does not perform a payment
    return {
        'accountConnected': True,
        'sufficientFunds': sufficient,
        'paymentError': (
            None if sufficient else 'Insufficient funds.'
        ),
        'paymentMode': 'Simulated'
    }


# Service task 13 - Increment retry count
async def increment_retry_count(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the current payment retry information
    variables = job.variables.to_dict()

    # Retrieve the previous retry count and increase it by one
    # Default to zero if this is the first recorded attempt
    count = parse_quantity(
        variables.get('retryCount', 0)
    ) + 1

    # Display the updated retry count during testing
    job.log.info(
        f'Retry count increased to: {count}'
    )

    # Return the updated count for the next BPMN gateway
    # The existing gateway checks whether the count is greater than three
    return {
        'retryCount': count,
        'retryLimitExceeded': count > 3
    }


# Service task 14 - Cancel order
async def cancel_order(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the current order information
    variables = job.variables.to_dict()

    # Retrieve the order record if one has already been created
    # Use an empty dictionary if no record exists
    record = variables.get('orderRecord') or {}

    # Ensure the order record has the expected data structure
    if not isinstance(record, dict):
        raise ValueError('Invalid order record.')

    # Copy the record before applying changes
    record = record.copy()

    # Update the order status to indicate that it has been cancelled
    record.update(
        orderStatus='Cancelled',
        orderPlaced=False
    )

    job.log.info(
        'Simulated order marked as cancelled.'
    )

    # Return the updated order record and cancellation variables
    # This does not cancel or refund a real financial transaction
    return {
        'orderRecord': record,
        'orderStatus': 'Cancelled',
        'orderPlaced': False,
        'orderCancelled': True
    }


# Service task 15 - Retry process
async def retry_process(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the current retry count and payment information
    variables = job.variables.to_dict()

    count = parse_quantity(
        variables.get('retryCount', 0)
    )

    # Prevent further attempts once the BPMN retry limit has been exceeded
    if count > 3:
        raise ValueError(
            'The retry limit has been exceeded.'
        )

    job.log.info(
        f'Preparing payment retry. Current count: {count}'
    )

    # Reset the previous payment result so another attempt can take place
    # The retry count is preserved because a separate worker increments it
    # The order remains pending until a successful attempt is made
    return {
        'retryCount': count,
        'retryRequested': True,
        'paymentSuccessful': False,
        'orderPlaced': False,
        'orderCancelled': False,
        'orderStatus': 'Pending',

        # Clear the previous payment error before retrying
        'paymentError': None
    }


# Service task 16 - Empty basket and restrict account for 24 hours
async def restrict_customer_account(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the customer information and retry count
    variables = job.variables.to_dict()

    # A customer ID is required to associate the restriction with an account
    if not variables.get('customerId'):
        raise ValueError(
            'Customer ID could not be found.'
        )

    # Only apply the restriction when the retry limit has been exceeded
    if parse_quantity(variables.get('retryCount', 0)) <= 3:
        raise ValueError(
            'Customer has not exceeded the retry limit.'
        )

    # Record the current time using UTC to avoid timezone inconsistencies
    start = datetime.now(timezone.utc)

    # Calculate when the 24-hour restriction should expire
    end = start + timedelta(hours=24)

    # Convert the timestamps into strings for Camunda process variables
    start_value = start.isoformat()
    end_value = end.isoformat()

    # Check whether a restriction has already been applied
    # Preserve the existing expiry time if the same job is repeated
    # This prevents the restriction from being unnecessarily extended
    if (
        variables.get('accountRestricted') is True
        and variables.get('restrictionEnd')
    ):
        end_value = variables['restrictionEnd']

        start_value = (
            variables.get('restrictionStart')
            or start_value
        )

    # Display the restriction expiry time for testing
    job.log.info(
        f'Simulated account restriction ends: {end_value}'
    )

    # Empty the basket and reset its total
    # Store the restriction details within the current Camunda process
    # Persistent account-level enforcement would require shared storage
    return {
        'basket': [],
        'basketTotal': 0,
        'basketEmpty': True,
        'accountRestricted': True,
        'restrictionStart': start_value,
        'restrictionEnd': end_value,
        'restrictionReason': 'Payment retry limit exceeded.',
        'orderPlaced': False,
        'orderStatus': 'Cancelled'
    }


# Registers all Python workers when main.py is executed
def register_workers(
    client: CamundaAsyncClient
) -> None:

    # Each tuple contains the BPMN Job Type and its Python function
    # The Job Type must match the value configured in Camunda
    # Individual entries can be commented out during integration testing
    workers = [

        # Supporting message workers
        ('submit-product-listing', submit_product_listing),
        ('submit-product-acceptance', submit_product_acceptance),

        # Product listing and publication workers
        ('validate-product-information', validate_product_information),
        ('update-product-record', update_product_record),
        ('set-product-available', set_product_available),
        ('set-product-unavailable', set_product_unavailable),
        ('publish-product', publish_product),
        ('verify-organic-certificate', verify_organic_certificate),

        # Inventory and seasonal availability workers
        ('decrement-inventory', decrement_inventory),
        ('mark-out-of-stock', mark_out_of_stock),
        ('Stay-out-of-stock', stay_out_of_stock),
        ('reactivate-product', reactivate_product),
        ('mark-season-expired', mark_season_expired),

        # Customer and order management workers
        # Proposed Job Types are used where the BPMN configuration is missing
        ('connect-customer-account', connect_customer_account),
        ('retryCount + 1', increment_retry_count),
        ('cancel-order', cancel_order),
        ('retryCount', retry_process),
        ('restrict-customer-account', restrict_customer_account),
    ]

    # Loop through the list instead of repeating the registration code
    for job_type, callback in workers:

        # Configure the Job Type and the time allowed to complete a job
        # The timeout is set to 30 seconds
        config = WorkerConfig(
            job_type=job_type,
            job_timeout_milliseconds=30000
        )

        # Register the Python function with the corresponding Camunda Job Type
        # Camunda can then assign matching jobs to this worker
        client.create_job_worker(
            config=config,
            callback=callback
        )

        # Confirm that each worker has been registered successfully
        print(f'Registered worker: {job_type}')
