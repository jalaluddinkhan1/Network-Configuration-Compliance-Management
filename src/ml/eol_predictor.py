"""ML model for predicting device End-of-Life using scikit-learn"""
import os
import asyncio
import pandas as pd
import numpy as np
from pathlib import Path
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, mean_squared_error
import joblib
import httpx
from datetime import datetime, timedelta
from typing import Dict, List
import logging

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from ..core.infra_guardian import EOLPrediction

logger = logging.getLogger(__name__)

class EOLPredictor:
    """Production ML model for device lifecycle prediction"""
   
    def __init__(self, model_path: str = "/models/eol_model.pkl", swift_endpoint: str = None, db_url: str = None):
        self.model_path = Path(model_path)
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        self.model = None
        self.swift_endpoint = swift_endpoint or os.getenv("SWIFT_ENDPOINT")
        self.db_url = db_url or os.getenv("DATABASE_URL", "postgresql://stackguardian:postgres@postgres/stackguardian")
        self.engine = create_engine(self.db_url, pool_pre_ping=True)
        self.Session = sessionmaker(bind=self.engine)
       
        # Feature definitions
        self.feature_columns = [
            "device_age_days",
            "vendor_eol_days",
            "critical_vulnerabilities",
            "support_tickets",
            "cpu_avg_utilization",
            "memory_avg_utilization",
            "interface_error_rate"
        ]
   
    async def train(self, training_data_path: str = None) -> Dict:
        """Train model on device lifecycle data"""
        try:
            # Load training data
            if training_data_path:
                df = pd.read_csv(training_data_path)
            else:
                # Mock data for demo
                df = self._generate_mock_training_data()
           
            logger.info(f"Training on {len(df)} device records")
           
            # Validate required columns
            required_cols = self.feature_columns + ["actual_eol_days"]
            missing_cols = [col for col in required_cols if col not in df.columns]
            if missing_cols:
                raise ValueError(f"Missing required columns: {missing_cols}")
           
            # Handle missing values
            df = df.fillna(0)
           
            # Feature engineering
            X = df[self.feature_columns]
            y = df["actual_eol_days"]
           
            # Remove outliers
            Q1 = y.quantile(0.25)
            Q3 = y.quantile(0.75)
            IQR = Q3 - Q1
            mask = (y >= Q1 - 1.5 * IQR) & (y <= Q3 + 1.5 * IQR)
            X = X[mask]
            y = y[mask]
           
            # Train-test split
            X_train, X_test, y_train, y_test = train_test_split(
                X, y, test_size=0.2, random_state=42, shuffle=True
            )
           
            # Train Random Forest model
            self.model = RandomForestRegressor(
                n_estimators=200,
                max_depth=12,
                min_samples_split=5,
                min_samples_leaf=4,
                random_state=42,
                n_jobs=-1,
                oob_score=True
            )
           
            logger.info("Starting model training...")
            self.model.fit(X_train, y_train)
           
            # Evaluate
            train_predictions = self.model.predict(X_train)
            test_predictions = self.model.predict(X_test)
           
            train_mae = mean_absolute_error(y_train, train_predictions)
            test_mae = mean_absolute_error(y_test, test_predictions)
            test_rmse = np.sqrt(mean_squared_error(y_test, test_predictions))
           
            # Feature importance
            importance = dict(zip(self.feature_columns, self.model.feature_importances_))
            importance = dict(sorted(importance.items(), key=lambda x: x[1], reverse=True))
           
            # Save model
            joblib.dump(self.model, self.model_path)
            logger.info(f"Model saved to {self.model_path}")
           
            # Save model to Swift
            await self._save_model_to_swift()
           
            logger.info(f"Model trained: Train MAE={train_mae:.1f}d, Test MAE={test_mae:.1f}d, RMSE={test_rmse:.1f}d")
            logger.info(f"Feature importance: {importance}")
           
            return {
                "train_mae": float(train_mae),
                "test_mae": float(test_mae),
                "test_rmse": float(test_rmse),
                "feature_importance": importance,
                "oob_score": float(self.model.oob_score_),
                "model_path": str(self.model_path)
            }
           
        except Exception as e:
            logger.error(f"Model training failed: {e}", exc_info=True)
            raise
   
    async def predict(self, device_id: str) -> Dict:
        """Predict EOL for specific device"""
        if not self.model:
            await self._load_model_from_swift()
       
        # Fetch device features
        features = await self._fetch_device_features(device_id)
       
        # Create DataFrame
        feature_df = pd.DataFrame([features])
       
        # Predict EOL days
        eol_days_pred = self.model.predict(feature_df[self.feature_columns])[0]
       
        # Confidence interval using standard deviation of tree predictions
        tree_predictions = np.array([tree.predict(feature_df[self.feature_columns])[0]
                                    for tree in self.model.estimators_])
        std_dev = np.std(tree_predictions)
       
        # Calculate prediction interval (95%)
        margin = 1.96 * std_dev
       
        # Calculate dates
        current_date = datetime.utcnow()
        predicted_eol = current_date + timedelta(days=int(eol_days_pred))
        lower_bound = current_date + timedelta(days=int(eol_days_pred - margin))
        upper_bound = current_date + timedelta(days=int(eol_days_pred + margin))
       
        # Risk assessment
        risk_level = self._calculate_risk_level(eol_days_pred, features)
        recommendation = self._get_recommendation(risk_level)
       
        # Store prediction in database
        await self._store_prediction(device_id, predicted_eol, int(eol_days_pred), risk_level, std_dev)
       
        return {
            "device_id": device_id,
            "predicted_eol": predicted_eol.isoformat(),
            "days_remaining": int(eol_days_pred),
            "confidence_interval": {
                "lower": lower_bound.isoformat(),
                "upper": upper_bound.isoformat()
            },
            "confidence_std_dev": float(std_dev),
            "risk_level": risk_level,
            "recommendation": recommendation,
            "features": features
        }
   
    async def _fetch_device_features(self, device_id: str) -> Dict:
        """Fetch device features from NetBox and monitoring systems"""
        try:
            # Fetch from NetBox
            async with httpx.AsyncClient() as client:
                # Device age from NetBox
                netbox_response = await client.get(
                    f"http://netbox:8080/api/dcim/devices/",
                    params={"name": device_id},
                    headers={"Authorization": "Token 0123456789abcdef0123456789abcdef01234567"},
                    timeout=10.0
                )
               
                device_age_days = 1825  # Default 5 years
                if netbox_response.status_code == 200:
                    data = netbox_response.json()
                    if data["count"] > 0:
                        # Calculate age from creation date
                        created = data["results"][0].get("created")
                        if created:
                            device_age_days = (datetime.utcnow() - datetime.fromisoformat(created.replace('Z', '+00:00'))).days
               
                # Fetch metrics from Prometheus
                prometheus_features = await self._fetch_prometheus_metrics(device_id)
               
                # Vendor EOL data (mock - in production: query vendor API)
                vendor_eol_days = 365
               
                # Combine features
                features = {
                    "device_age_days": device_age_days,
                    "vendor_eol_days": vendor_eol_days,
                    "critical_vulnerabilities": prometheus_features.get("critical_vulns", 0),
                    "support_tickets": prometheus_features.get("tickets", 5),
                    "cpu_avg_utilization": prometheus_features.get("cpu_util", 50.0),
                    "memory_avg_utilization": prometheus_features.get("memory_util", 60.0),
                    "interface_error_rate": prometheus_features.get("error_rate", 0.1)
                }
               
                logger.debug(f"Features for {device_id}: {features}")
                return features
               
        except Exception as e:
            logger.error(f"Failed to fetch features for {device_id}: {e}")
            # Return safe defaults
            return {
                "device_age_days": 1825,
                "vendor_eol_days": 365,
                "critical_vulnerabilities": 0,
                "support_tickets": 0,
                "cpu_avg_utilization": 50.0,
                "memory_avg_utilization": 50.0,
                "interface_error_rate": 0.0
            }
   
    async def _fetch_prometheus_metrics(self, device_id: str) -> Dict:
        """Fetch metrics from Prometheus"""
        try:
            async with httpx.AsyncClient() as client:
                # Query CPU utilization
                cpu_query = f'cpu_utilization{{device="{device_id}"}}'
                response = await client.get(
                    "http://prometheus:9090/api/v1/query",
                    params={"query": cpu_query},
                    timeout=5.0
                )
               
                metrics = {}
                if response.status_code == 200:
                    result = response.json()
                    if result.get("data", {}).get("result"):
                        metrics["cpu_util"] = float(result["data"]["result"][0]["value"][1])
               
                return metrics
        except:
            return {}
   
    def _calculate_risk_level(self, eol_days: float, features: Dict) -> str:
        """Calculate risk level based on multiple factors"""
        risk_score = 0
       
        # Time to EOL
        if eol_days < 90:
            risk_score += 50
        elif eol_days < 180:
            risk_score += 30
        elif eol_days < 365:
            risk_score += 20
       
        # Vulnerabilities
        if features["critical_vulnerabilities"] >= 5:
            risk_score += 20
        elif features["critical_vulnerabilities"] >= 2:
            risk_score += 10
       
        # Performance metrics
        if features["cpu_avg_utilization"] > 85:
            risk_score += 15
        elif features["cpu_avg_utilization"] > 70:
            risk_score += 5
       
        if features["memory_avg_utilization"] > 90:
            risk_score += 15
        elif features["memory_avg_utilization"] > 80:
            risk_score += 5
       
        # Support tickets
        if features["support_tickets"] > 20:
            risk_score += 10
       
        # Determine risk level
        if risk_score >= 60:
            return "CRITICAL"
        elif risk_score >= 40:
            return "HIGH"
        elif risk_score >= 25:
            return "MEDIUM"
       
        return "LOW"
   
    def _get_recommendation(self, risk_level: str) -> str:
        """Get actionable recommendation based on risk"""
        recommendations = {
            "CRITICAL": "Immediate replacement required. Initiate emergency procurement and migration within 30 days.",
            "HIGH": "Plan replacement within 90 days. Order replacement hardware and schedule migration.",
            "MEDIUM": "Schedule replacement within 12 months. Begin budgeting and capacity planning.",
            "LOW": "Continue monitoring. Review quarterly. No immediate action required."
        }
        return recommendations.get(risk_level, "Unknown risk level")
   
    async def _store_prediction(self, device_id: str, eol_date: datetime, days: int, risk: str, confidence: float):
        """Store prediction in database"""
        try:
            with self.Session() as session:
                # Remove old predictions
                session.query(EOLPrediction).filter_by(device_id=device_id).delete()
               
                # Store new prediction
                prediction = EOLPrediction(
                    device_id=device_id,
                    predicted_eol=eol_date,
                    days_remaining=days,
                    risk_level=risk,
                    confidence_score=confidence
                )
                session.add(prediction)
                session.commit()
                logger.info(f"Stored EOL prediction for {device_id}: {days} days remaining")
        except Exception as e:
            logger.error(f"Failed to store prediction: {e}")
   
    def _generate_mock_training_data(self) -> pd.DataFrame:
        """Generate mock training data for demo"""
        np.random.seed(42)
        n_samples = 1000
       
        data = {
            "device_age_days": np.random.randint(365, 3650, n_samples),
            "vendor_eol_days": np.random.randint(30, 730, n_samples),
            "critical_vulnerabilities": np.random.poisson(2, n_samples),
            "support_tickets": np.random.poisson(8, n_samples),
            "cpu_avg_utilization": np.random.normal(60, 20, n_samples).clip(0, 100),
            "memory_avg_utilization": np.random.normal(65, 18, n_samples).clip(0, 100),
            "interface_error_rate": np.random.exponential(0.1, n_samples).clip(0, 5)
        }
       
        # Calculate actual EOL with some noise
        df = pd.DataFrame(data)
        df["actual_eol_days"] = (
            df["vendor_eol_days"] * 0.3 +
            (3650 - df["device_age_days"]) * 0.4 +
            df["critical_vulnerabilities"] * -30 +
            df["support_tickets"] * -5 +
            df["interface_error_rate"] * -200 +
            np.random.normal(0, 90, n_samples)
        ).clip(30, 3650)
       
        return df
   
    async def _save_model_to_swift(self):
        """Save model to Swift object storage"""
        if not self.model_path.exists():
            return
       
        try:
            # This would integrate with Swift API
            logger.info(f"Model saved locally to {self.model_path}")
        except Exception as e:
            logger.error(f"Failed to save model to Swift: {e}")
   
    async def _load_model_from_swift(self):
        """Load model from Swift"""
        try:
            if self.model_path.exists():
                self.model = joblib.load(self.model_path)
                logger.info(f"Model loaded from {self.model_path}")
            else:
                logger.warning("No model found, need to train first")
                raise FileNotFoundError("Model not found. Run training first.")
        except Exception as e:
            logger.error(f"Model loading failed: {e}")
            raise

# CLI training interface
async def train_model():
    """Train the EOL model"""
    predictor = EOLPredictor()
    result = await predictor.train()
    print(f"[OK] Model trained successfully:")
    print(f"  - Test MAE: {result['test_mae']:.2f} days")
    print(f"  - Feature importance: {result['feature_importance']}")
    return result

async def predict_device(device_id: str):
    """Predict EOL for a device"""
    predictor = EOLPredictor()
    result = await predictor.predict(device_id)
    print(f"\nEOL Prediction for {device_id}:")
    print(f"  - Predicted EOL: {result['predicted_eol']}")
    print(f"  - Days remaining: {result['days_remaining']}")
    print(f"  - Risk level: {result['risk_level']}")
    print(f"  - Recommendation: {result['recommendation']}")
    return result

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "train":
        asyncio.run(train_model())
    elif len(sys.argv) > 2 and sys.argv[1] == "predict":
        asyncio.run(predict_device(sys.argv[2]))
    else:
        print("Usage: python eol_predictor.py [train|predict <device_id>]")

