CREATE TABLE restaurants (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    city TEXT NOT NULL,
    cuisine TEXT NOT NULL,
    description TEXT NOT NULL,
    lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lng DOUBLE PRECISION NOT NULL CHECK (lng BETWEEN -180 AND 180),
    rating DOUBLE PRECISION NOT NULL CHECK (rating BETWEEN 0 AND 5),
    open_hours TEXT NOT NULL,
    is_open BOOLEAN NOT NULL,
    price_band SMALLINT NOT NULL CHECK (price_band BETWEEN 1 AND 4)
);
CREATE INDEX restaurants_city_open ON restaurants (city, is_open);
CREATE TABLE dishes (
    id TEXT PRIMARY KEY NOT NULL,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    veg_type TEXT NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg')),
    jain_friendly BOOLEAN NOT NULL CHECK (NOT jain_friendly OR veg_type = 'veg'),
    spice_level SMALLINT NOT NULL CHECK (spice_level BETWEEN 0 AND 5),
    price_paise INTEGER NOT NULL CHECK (price_paise > 0),
    prep_minutes INTEGER NOT NULL CHECK (prep_minutes > 0),
    rating DOUBLE PRECISION NOT NULL CHECK (rating BETWEEN 0 AND 5)
);
CREATE INDEX dishes_menu ON dishes (restaurant_id, veg_type, price_paise);
CREATE TABLE allergens (name TEXT PRIMARY KEY NOT NULL);
CREATE TABLE dish_allergens (
    dish_id TEXT NOT NULL REFERENCES dishes(id),
    allergen TEXT NOT NULL REFERENCES allergens(name),
    PRIMARY KEY (dish_id, allergen)
);
CREATE INDEX allergens_dishes ON dish_allergens (allergen, dish_id);
CREATE TABLE catalogue_versions (
    version INTEGER PRIMARY KEY,
    source_sha256 TEXT NOT NULL,
    schema_sha256 TEXT NOT NULL
);
