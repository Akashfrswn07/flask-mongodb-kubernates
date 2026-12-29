from datetime import datetime, timezone
import os

from flask import Flask, jsonify, request
from pymongo import MongoClient
from pymongo.errors import PyMongoError

app = Flask(__name__)

MONGODB_URI = os.environ.get("MONGODB_URI")
if not MONGODB_URI:
    raise RuntimeError("MONGODB_URI environment variable is required")

client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
db = client[os.environ.get("MONGODB_DATABASE", "flask_db")]
collection = db.data


@app.get("/")
def index():
    now = datetime.now(timezone.utc).isoformat()
    return f"Welcome to the Flask app! The current time is: {now}"


@app.route("/data", methods=["GET", "POST"])
def data():
    try:
        if request.method == "POST":
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({"error": "Request body must be a JSON object"}), 400
            result = collection.insert_one(payload)
            return jsonify({"status": "Data inserted", "id": str(result.inserted_id)}), 201

        documents = list(collection.find({}, {"_id": 0}))
        return jsonify(documents), 200
    except PyMongoError:
        app.logger.exception("MongoDB operation failed")
        return jsonify({"error": "Database operation failed"}), 503


@app.get("/health")
def health():
    try:
        client.admin.command("ping")
        return jsonify({"status": "ok", "database": "connected"}), 200
    except PyMongoError:
        return jsonify({"status": "unavailable", "database": "disconnected"}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
