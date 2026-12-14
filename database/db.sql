DROP DATABASE IF EXISTS marketplace_db;

CREATE DATABASE marketplace_db;

USE marketplace_db;

CREATE TABLE producers (
    producer_id INT AUTO_INCREMENT PRIMARY KEY,
    producer_name VARCHAR(100) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    farm_address VARCHAR(255) NOT NULL,
    registration_date DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE customers (
    customer_id INT AUTO_INCREMENT PRIMARY KEY,
    first_name VARCHAR(100) NOT NULL,
    last_name VARCHAR(100) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    phone_number VARCHAR(20),
    delivery_address VARCHAR(255),
    registration_date DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE categories (
    category_id INT AUTO_INCREMENT PRIMARY KEY,
    category_name VARCHAR(100) NOT NULL UNIQUE,
    category_description TEXT
);

CREATE TABLE products (
    product_id INT AUTO_INCREMENT PRIMARY KEY,
    producer_id INT NOT NULL,
    category_id INT NOT NULL,

    product_name VARCHAR(150) NOT NULL,
    description TEXT NOT NULL,
    price DECIMAL(10,2) NOT NULL,
    farm_origin VARCHAR(255) NOT NULL,

    harvest_date DATE,
    is_organic BOOLEAN DEFAULT FALSE,
    best_before_date DATE,

    product_status ENUM(
        'DRAFT',
        'PENDING_VALIDATION',
        'PENDING_VERIFICATION',
        'PUBLISHED',
        'REJECTED',
        'UNAVAILABLE'
    ) DEFAULT 'DRAFT',

    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT fk_products_producer
        FOREIGN KEY (producer_id)
        REFERENCES producers(producer_id),

    CONSTRAINT fk_products_category
        FOREIGN KEY (category_id)
        REFERENCES categories(category_id),

    CONSTRAINT chk_product_price
        CHECK (price >= 0),

    CONSTRAINT chk_product_dates
        CHECK (
            best_before_date IS NULL
            OR harvest_date IS NULL
            OR best_before_date >= harvest_date
        )
);

CREATE TABLE inventory (
    inventory_id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL UNIQUE,
    available_quantity INT NOT NULL DEFAULT 0,

    last_updated DATETIME DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT fk_inventory_product
        FOREIGN KEY (product_id)
        REFERENCES products(product_id),

    CONSTRAINT chk_inventory_quantity
        CHECK (available_quantity >= 0)
);

CREATE TABLE availability (
    availability_id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL,

    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,

    CONSTRAINT fk_availability_product
        FOREIGN KEY (product_id)
        REFERENCES products(product_id),

    CONSTRAINT chk_availability_dates
        CHECK (end_date >= start_date)
);

CREATE TABLE certifications (
    certification_id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL UNIQUE,

    certification_number VARCHAR(100) NOT NULL,
    certification_body VARCHAR(150) NOT NULL,

    verification_status ENUM(
        'PENDING',
        'VERIFIED',
        'FAILED',
        'SERVICE_UNAVAILABLE'
    ) DEFAULT 'PENDING',

    verification_date DATETIME,
    verification_response TEXT,

    CONSTRAINT fk_certifications_product
        FOREIGN KEY (product_id)
        REFERENCES products(product_id)
);

CREATE TABLE allergens (
    allergen_id INT AUTO_INCREMENT PRIMARY KEY,
    allergen_name VARCHAR(100) NOT NULL UNIQUE,
    allergen_description TEXT
);

CREATE TABLE product_allergens (
    product_id INT NOT NULL,
    allergen_id INT NOT NULL,

    PRIMARY KEY (product_id, allergen_id),

    CONSTRAINT fk_product_allergens_product
        FOREIGN KEY (product_id)
        REFERENCES products(product_id),

    CONSTRAINT fk_product_allergens_allergen
        FOREIGN KEY (allergen_id)
        REFERENCES allergens(allergen_id)
);

CREATE TABLE validation_records (
    validation_id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL,

    validation_status ENUM(
        'PENDING',
        'PASSED',
        'FAILED'
    ) DEFAULT 'PENDING',

    error_details TEXT,
    validation_date DATETIME DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_validation_product
        FOREIGN KEY (product_id)
        REFERENCES products(product_id)
);

CREATE TABLE orders (
    order_id INT AUTO_INCREMENT PRIMARY KEY,
    customer_id INT NOT NULL,

    order_date DATETIME DEFAULT CURRENT_TIMESTAMP,

    order_status ENUM(
        'PENDING',
        'CONFIRMED',
        'PROCESSING',
        'DISPATCHED',
        'DELIVERED',
        'CANCELLED'
    ) DEFAULT 'PENDING',

    total_amount DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    delivery_address VARCHAR(255) NOT NULL,

    CONSTRAINT fk_orders_customer
        FOREIGN KEY (customer_id)
        REFERENCES customers(customer_id),

    CONSTRAINT chk_order_total
        CHECK (total_amount >= 0)
);

CREATE TABLE order_items (
    order_item_id INT AUTO_INCREMENT PRIMARY KEY,
    order_id INT NOT NULL,
    product_id INT NOT NULL,

    quantity INT NOT NULL,
    unit_price DECIMAL(10,2) NOT NULL,

    CONSTRAINT fk_order_items_order
        FOREIGN KEY (order_id)
        REFERENCES orders(order_id),

    CONSTRAINT fk_order_items_product
        FOREIGN KEY (product_id)
        REFERENCES products(product_id),

    CONSTRAINT chk_order_quantity
        CHECK (quantity > 0),

    CONSTRAINT chk_order_unit_price
        CHECK (unit_price >= 0)
);

DELIMITER //

CREATE TRIGGER update_product_availability
AFTER UPDATE ON inventory
FOR EACH ROW
BEGIN

    -- Stock reaches zero:
    -- Make published product unavailable.

    IF NEW.available_quantity = 0 THEN

        UPDATE products
        SET product_status = 'UNAVAILABLE'
        WHERE product_id = NEW.product_id
        AND product_status = 'PUBLISHED';

    -- Stock replenished:
    -- Check whether seasonal availability is valid.

    ELSEIF NEW.available_quantity > 0 THEN

        UPDATE products p
        SET p.product_status = 'PUBLISHED'
        WHERE p.product_id = NEW.product_id
        AND p.product_status = 'UNAVAILABLE'

        AND EXISTS (
            SELECT 1
            FROM availability a
            WHERE a.product_id = p.product_id
            AND a.is_active = TRUE
            AND CURRENT_DATE BETWEEN
                a.start_date AND a.end_date
        );

    END IF;

END //

DELIMITER ;

INSERT INTO categories (
    category_name,
    category_description
)
VALUES
('Fruit', 'Fresh fruit products'),
('Vegetables', 'Fresh vegetables'),
('Dairy', 'Milk and dairy products'),
('Bakery', 'Bread and baked products'),
('Meat', 'Fresh meat products'),
('Drinks', 'Beverages and drinks');

INSERT INTO allergens (
    allergen_name,
    allergen_description
)
VALUES
('Gluten', 'Cereals containing gluten'),
('Milk', 'Milk and dairy products'),
('Eggs', 'Eggs and egg products'),
('Peanuts', 'Peanuts and peanut products'),
('Tree Nuts', 'Tree nuts and their products'),
('Soya', 'Soya and soya products'),
('Fish', 'Fish and fish products'),
('Crustaceans', 'Crustaceans and their products'),
('Mustard', 'Mustard and mustard products'),
('Celery', 'Celery and celery products');

SHOW TABLES;

DESCRIBE producers;
DESCRIBE customers;
DESCRIBE categories;
DESCRIBE products;
DESCRIBE inventory;
DESCRIBE availability;
DESCRIBE certifications;
DESCRIBE allergens;
DESCRIBE product_allergens;
DESCRIBE validation_records;
DESCRIBE orders;
DESCRIBE order_items;
