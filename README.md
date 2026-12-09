# Project Overview

This project implements a Distributed Database (DDB) for a Commercial Store Inventory System powered by CockroachDB. Designed to handle high-concurrency retail operations across multiple store branches or warehouses, the system ensures real-time inventory accuracy, prevents overselling, and remains operational even during node failures.

# Key Capabilities
Inventory & Stock Management: Tracks products, categories, stock levels, and warehouse/branch allocations in real time.

### Order & Supplier Tracking: Manages purchase orders, supplier records, and customer sales transactions seamlessly.

### Strong Consistency (ACID): Leverages CockroachDB’s serializable isolation to prevent race conditions (such as concurrent checkouts depleting the same stock item).

### Fault Tolerance & High Availability: Distributes and replicates data across a multi-node cluster using Raft consensus, ensuring zero downtime if a node goes offline.

### Horizontal Scalability: Supports seamless scaling as product catalogs, store locations, and transaction volumes grow.
