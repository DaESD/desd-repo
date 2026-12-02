# Import date and datetime to work with dates submitted through the Camunda form
from datetime import date, datetime

# Import uuid to generate a unique ID for each product listing
import uuid

# Any allows variables to contain different data types, such as strings, numbers or lists
from typing import Any

# Import the Camunda SDK classes needed to connect to the cluster and register workers
from camunda_orchestration_sdk import (
    CamundaAsyncClient,  # Handles the asynchronous connection to Camunda
    ConnectedJobContext,  # Provides access to the job and its process variables
    MessagePublicationRequest,  # Used to create a message that can be sent to another process
    MessagePublicationRequestVariables,  # Stores the variables included in the message
    WorkerConfig,  # Contains the settings for each job worker
)


# Function to check whether a form field has actually been filled in
def has_value(value: Any) -> bool:

    """Check whether a form field contains a value."""

    # If the value is None, the field has not been given a value
    if value is None:
        return False

    # If the value is a string, remove any spaces before checking if it is empty
    if isinstance(value, str):
        return value.strip() != ""

    # If the value is a list or dictionary, check that it contains something
    if isinstance(value, (list, dict)):
        return len(value) > 0

    # If none of the checks above apply, treat the value as filled in
    return True


# Function to convert a date received from Camunda into a Python date
def parse_date(value: Any) -> date | None:

    """Convert a Camunda date value into a Python date."""

    # Check if the value is already a datetime object
    if isinstance(value, datetime):
        return value.date()

    # If the value is already a date, there is no need to convert it
    if isinstance(value, date):
        return value

    # Camunda may send dates as strings, so check if the value is a string
    if isinstance(value, str):
        try:
            # Convert the string into a datetime object
            # Replace Z with +00:00 so Python can handle the UTC timezone format
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")
            ).date()

        # If the first conversion does not work, try another date format
        except ValueError:
            try:
                # Use the first 10 characters to extract a date such as YYYY-MM-DD
                return date.fromisoformat(value[:10])

            # Return None if the string is not a valid date
            except ValueError:
                return None

    # Return None if the value is not a supported date format
    return None


# Asynchronous worker that checks the product information submitted by the producer
async def validate_product_information(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Get the product details submitted through the Camunda form as a dictionary
    variables = job.variables.to_dict()

    # Display the variables received by the Marketplace System validation worker
    print("MARKETPLACE VARIABLES:", variables)

    # Create an empty list to store any validation errors
    errors = []

    # List all the fields that must be completed before a product can be submitted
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

    # Go through each required field and check whether it has been completed
    for field in required_fields:

        # Use has_value to check whether the field is empty or missing
        if not has_value(variables.get(field)):

            # Add an error message if a mandatory field has not been completed
            errors.append(f"Missing mandatory field: {field}")

    # Check that the product price is a valid positive number
    try:

        # Convert the submitted price into a float so it can be checked numerically
        price = float(variables.get("price"))

        # A product cannot have a price of zero or less
        if price <= 0:
            errors.append("Price must be greater than zero.")

    # Handle cases where the price cannot be converted into a number
    except (TypeError, ValueError):

        # Only add this error if the producer actually entered something
        if has_value(variables.get("price")):
            errors.append("Price must be a valid number.")

    # Check that the product weight is valid
    try:

        # Convert the submitted weight into a float
        weight = float(variables.get("weight"))

        # Make sure the weight is greater than zero
        if weight <= 0:
            errors.append("Weight must be greater than zero.")

    # Handle cases where the weight is not a valid number
    except (TypeError, ValueError):

        # Only add this error if the weight field contains a value
        if has_value(variables.get("weight")):
            errors.append("Weight must be a valid number.")

    # Check that the starting stock quantity is a whole number of at least 1
    try:

        # Convert the quantity into a float so decimal values can also be checked
        quantity = float(variables.get("quantity"))

        # Reject quantities below 1 or values containing a decimal part
        if quantity < 1 or not quantity.is_integer():
            errors.append("Quantity must be a whole number of at least 1.")

    # Handle cases where the quantity cannot be converted into a number
    except (TypeError, ValueError):

        # Handle cases where the quantity is not a valid number
        if has_value(variables.get("quantity")):
            errors.append("Quantity must be a valid number.")

    # Define the product categories that are allowed on the submission form
    valid_categories = ["vegetable", "fruit", "Grocery"]

    # Get the category selected by the producer
    category = variables.get("product_category")

    # Check that the selected category matches one of the allowed options
    if has_value(category) and category not in valid_categories:
        errors.append("Invalid product category.")

    # Convert the availability dates into Python date objects
    start_date = parse_date(variables.get("start_date"))
    end_date = parse_date(variables.get("end_date"))

    # Check whether the start date was provided in a valid format
    if has_value(variables.get("start_date")) and start_date is None:
        errors.append("Invalid availability start date.")

    # Check whether the end date was provided in a valid format
    if has_value(variables.get("end_date")) and end_date is None:
        errors.append("Invalid availability end date.")

    # Make sure the end date is not earlier than the start date
    if start_date and end_date and end_date < start_date:
        errors.append("Availability end date cannot be before start date.")

    # Get the allergens selected by the producer
    # An empty list is used if no allergen information is available
    allergies = variables.get("allergies", [])

    # If only one allergen is received as a string, convert it into a list
    # This allows the next check to work with both strings and lists
    if isinstance(allergies, str):
        allergies = [allergies]

    # If Other was selected, the producer must provide more information
    if "Other" in allergies and not has_value(
        variables.get("otherallergen")
    ):

        # Add an error if the additional allergen information is missing
        errors.append("Please specify the other allergen.")

    # Only check certification details if the producer claims the product is organic
    if variables.get("organic_check") is True:

        # Make sure an organic certificate number has been provided
        if not has_value(variables.get("certificate_number")):
            errors.append("Organic certificate number is required.")

    # Validation passes only when the errors list is empty
    validation_passed = len(errors) == 0

    # Write the validation result to the Camunda job logs
    job.log.info(
        f"Product validation completed. Passed: {validation_passed}"
    )

    # If any errors were found, write them to the warning logs as well
    if errors:
        job.log.warning(f"Validation errors: {errors}")

    # Return the validation result and any errors to Camunda
    # These variables can be used by the gateway to decide which route to follow
    return {
        "validationPassed": validation_passed,
        "validationErrors": errors,
    }


# Asynchronous worker that sends the product details to the Marketplace System
# It is used by the producer-side Send Task in the BPMN diagram
async def submit_product_listing(
    job: ConnectedJobContext
) -> dict[str, Any]:

    # Get the product details from the producer process
    variables = job.variables.to_dict()

    # Display the variables received by the producer-side Send Task worker
    print("PRODUCER VARIABLES:", variables)

    # Generate a unique ID if the product does not already have one
    item_id = variables.get("itemId") or str(uuid.uuid4())

    # Add the generated ID to the product variables
    variables["itemId"] = item_id

    # Convert the product details into the format expected by the Camunda message API
    message_variables = MessagePublicationRequestVariables.from_dict(
        variables
    )

    # Publish a message to start the Marketplace System process
    await job.client.publish_message(

        # Create the message publication request
        data=MessagePublicationRequest(

            # Use the message name configured on the BPMN message start event
            name="Message_3sau35u",

            # Send the same item ID as the message correlation key
            correlation_key=item_id,

            # Include the product details and item ID in the message
            variables=message_variables,

            # Keep the message available for 60 seconds if it cannot be correlated immediately
            time_to_live=60000,
        )
    )

    # Record in the logs that the product listing request was sent
    job.log.info(
        f"Product listing request sent to Marketplace System. Item ID: {item_id}"
    )

    # Return the generated ID to the producer process as well
    return {"itemId": item_id}


# Function that registers all the job workers with the Camunda client
# This is called from main.py when the Python application starts
def register_workers(client: CamundaAsyncClient) -> None:

    # Create the configuration for the product validation worker
    validation_config = WorkerConfig(

        # This must match the job type configured on the BPMN service task
        job_type="validate-product-information",

        # Give the worker 30 seconds to complete a job before it times out
        job_timeout_milliseconds=30000,
    )

    # Register the validation function with Camunda using its configuration
    client.create_job_worker(
        config=validation_config,
        callback=validate_product_information,
    )

    # Print a message to confirm that the validation worker has been registered
    print("Registered worker: validate-product-information")

    # Create the configuration for the product submission worker
    submission_config = WorkerConfig(

        # This must match the job type on the producer-side Send Task
        job_type="submit-product-listing",

        # Give the worker 30 seconds to complete a job before it times out
        job_timeout_milliseconds=30000,
    )

    # Register the submission function with Camunda using its configuration
    client.create_job_worker(
        config=submission_config,
        callback=submit_product_listing,
    )

    # Print a message to confirm that the worker has been registered
    print("Registered worker: submit-product-listing")
