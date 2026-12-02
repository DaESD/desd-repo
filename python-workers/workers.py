from datetime import date, datetime
import uuid
from typing import Any

# Camunda SDK imports for connecting to the cluster and creating workers
from camunda_orchestration_sdk import (
    CamundaAsyncClient,
    ConnectedJobContext,
    MessagePublicationRequest,
    MessagePublicationRequestVariables,
    WorkerConfig,
)


# Checks whether a field has been filled in
def has_value(value: Any) -> bool:

    if value is None:
        return False

    # Remove whitespace before checking strings
    if isinstance(value, str):
        return value.strip() != ""

    if isinstance(value, (list, dict)):
        return len(value) > 0

    return True


# Converts dates received from Camunda into Python dates
def parse_date(value: Any) -> date | None:

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    # Camunda can return dates as strings
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")
            ).date()

        except ValueError:
            try:
                # Try YYYY-MM-DD format if the first conversion fails
                return date.fromisoformat(value[:10])

            except ValueError:
                return None

    return None


# Worker 1 - Validate mandatory fields and numeric constraints
async def validate_product_information(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product details from Camunda
    variables = job.variables.to_dict()

    # Used to check which variables are being received during testing
    print("MARKETPLACE VARIABLES:", variables)

    # Store any errors found during validation
    errors = []

    # Fields that must be completed by the producer
    required_fields = [
        "product_name",
        "price",
        "weight",
        "product_category",
        "product_description",
        "quantity",
        "start_date",
        "end_date",
        "allergies",
        "farm_origin",
    ]

    # Check for missing mandatory fields
    for field in required_fields:
        if not has_value(variables.get(field)):
            errors.append(f"Missing mandatory field: {field}")

    # Check that the price is greater than zero
    try:
        price = float(variables.get("price"))

        if price <= 0:
            errors.append("Price must be greater than zero.")

    except (TypeError, ValueError):
        if has_value(variables.get("price")):
            errors.append("Price must be a valid number.")

    # Check that the weight is greater than zero
    try:
        weight = float(variables.get("weight"))

        if weight <= 0:
            errors.append("Weight must be greater than zero.")

    except (TypeError, ValueError):
        if has_value(variables.get("weight")):
            errors.append("Weight must be a valid number.")

    # Quantity must be a whole number and at least 1
    try:
        quantity = float(variables.get("quantity"))

        if quantity < 1 or not quantity.is_integer():
            errors.append("Quantity must be a whole number of at least 1.")

    except (TypeError, ValueError):
        if has_value(variables.get("quantity")):
            errors.append("Quantity must be a valid number.")

    # Check that the selected category matches the options on the form
    valid_categories = ["vegetable", "fruit", "Grocery"]

    category = variables.get("product_category")

    if has_value(category) and category not in valid_categories:
        errors.append("Invalid product category.")

    # Convert the availability dates so they can be compared
    start_date = parse_date(variables.get("start_date"))
    end_date = parse_date(variables.get("end_date"))

    # Check whether both dates are valid
    if has_value(variables.get("start_date")) and start_date is None:
        errors.append("Invalid availability start date.")

    if has_value(variables.get("end_date")) and end_date is None:
        errors.append("Invalid availability end date.")

    # The end date cannot be before the start date
    if start_date and end_date and end_date < start_date:
        errors.append("Availability end date cannot be before start date.")

    # Retrieve the allergens selected on the form
    allergies = variables.get("allergies") or []

    # Convert a single allergen into a list if needed
    if isinstance(allergies, str):
        allergies = [allergies]

    # Additional information is required if Other is selected
    if "Other" in allergies and not has_value(
        variables.get("otherallergen")
    ):
        errors.append("Please specify the other allergen.")

    # Check whether the producer has claimed organic certification
    certification_claimed = variables.get("organic_check") is True

    # Certificate details are only required for organic products
    if certification_claimed:
        if not has_value(variables.get("certificate_number")):
            errors.append("Organic certificate number is required.")

    # Validation passes if no errors have been found
    validation_passed = len(errors) == 0

    job.log.info(
        f"Product validation completed. Passed: {validation_passed}"
    )

    # Display validation errors in the terminal for testing
    if errors:
        job.log.warning(f"Validation errors: {errors}")

    # Return the results for the gateways in the BPMN model
    return {
        "validationPassed": validation_passed,
        "validationErrors": errors,
        "certificationClaimed": certification_claimed,
    }


# Supporting worker for sending product details from the producer to the marketplace
async def submit_product_listing(
    job: ConnectedJobContext
) -> dict[str, Any]:

    variables = job.variables.to_dict()

    # Check that the producer's form data has been received
    print("PRODUCER VARIABLES:", variables)

    # Generate a unique item ID if one does not already exist
    item_id = variables.get("itemId") or str(uuid.uuid4())

    variables["itemId"] = item_id

    # Convert the product details into the format required by Camunda
    message_variables = MessagePublicationRequestVariables.from_dict(
        variables
    )

    # Send the product details to the Marketplace System
    await job.client.publish_message(
        data=MessagePublicationRequest(
            name="Message_3sau35u",
            correlation_key=item_id,
            variables=message_variables,

            # Keep the message available for 60 seconds
            time_to_live=60000,
        )
    )

    job.log.info(
        f"Product listing request sent to Marketplace System. Item ID: {item_id}"
    )

    # Store the item ID in the producer process
    return {
        "itemId": item_id,
    }


# Worker 2 - Submit product acceptance
async def submit_product_acceptance(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Retrieve the product information from the current process
    variables = job.variables.to_dict()

    print("ACCEPTANCE VARIABLES:", variables)

    # Generate an acceptance ID if one has not already been assigned
    acceptance_id = variables.get("productAcceptance") or str(uuid.uuid4())

    variables["productAcceptance"] = acceptance_id

    # Prepare the product information to be sent in the message
    message_variables = MessagePublicationRequestVariables.from_dict(
        variables
    )

    # Send the acceptance message to the receiving event in the BPMN model
    await job.client.publish_message(
        data=MessagePublicationRequest(
            name="Message_27jc5td",
            correlation_key=acceptance_id,
            variables=message_variables,
            time_to_live=60000,
        )
    )

    job.log.info(
        f"Product acceptance message sent successfully. Acceptance ID: {acceptance_id}"
    )

    # Return the acceptance ID for message correlation
    return {
        "productAcceptance": acceptance_id,
    }


# Registers the workers when main.py is run
def register_workers(client: CamundaAsyncClient) -> None:

    # Register the product validation worker
    validation_config = WorkerConfig(
        job_type="validate-product-information",
        job_timeout_milliseconds=30000,
    )

    client.create_job_worker(
        config=validation_config,
        callback=validate_product_information,
    )

    print("Registered worker: validate-product-information")

    # Register the product listing submission worker
    submission_config = WorkerConfig(
        job_type="submit-product-listing",
        job_timeout_milliseconds=30000,
    )

    client.create_job_worker(
        config=submission_config,
        callback=submit_product_listing,
    )

    print("Registered worker: submit-product-listing")

    # Register the product acceptance worker
    acceptance_config = WorkerConfig(
        job_type="submit-product-acceptance",
        job_timeout_milliseconds=30000,
    )

    client.create_job_worker(
        config=acceptance_config,
        callback=submit_product_acceptance,
    )

    print("Registered worker: submit-product-acceptance")
