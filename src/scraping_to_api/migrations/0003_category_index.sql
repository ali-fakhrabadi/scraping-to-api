-- The API compares categories in any case, so an index on the plain column never helped it.
CREATE INDEX books_category_lower ON books (lower(category));
DROP INDEX books_category;
