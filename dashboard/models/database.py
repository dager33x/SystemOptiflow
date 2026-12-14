# models/database.py
import os
import json

from datetime import datetime
from dotenv import load_dotenv
import logging
try:
    from supabase import create_client, Client
except ImportError:
    create_client = None
    Client = None

from typing import Dict, List, Optional, Any

import os
import sys

# Project root for configuration lookup.
workspace_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard.utils.paths import load_environment


def _load_environment():
    """Load operator configuration without bundling credentials in releases."""
    return load_environment()


_load_environment()

class TrafficDB:
    """Supabase database connection and operations"""
    
    def __init__(self):
        self.url: str = os.environ.get("SUPABASE_URL")
        self.key: str = os.environ.get("SUPABASE_KEY")
        self.supabase: Optional[Any] = None
        self.logger = self.setup_logging()
        
        # Initialize Supabase client
        self.initialize_supabase()
    
    def setup_logging(self):
        """Setup logging"""
        logging.basicConfig(level=logging.INFO)
        return logging.getLogger(__name__)
    
    def initialize_supabase(self) -> bool:
        """Initialize Supabase client with credentials"""
        if not self.url or not self.key:
            self.logger.warning("Supabase credentials not found in environment. Database operations will be limited.")
            return False
        
        try:
            if create_client is None:
                raise ImportError("supabase library not installed")
                
            self.supabase: Client = create_client(self.url, self.key)
            self.logger.info("Supabase client initialized successfully")
            return True
        except Exception as e:
            self.logger.error(f"Failed to initialize Supabase: {e}")
            return False
    
    def is_connected(self) -> bool:
        """Check if database is connected"""
        return self.supabase is not None
    
    # Vehicle Operations
    def save_vehicle(self, vehicle_type: str, lane: int) -> Optional[str]:
        """Save detected vehicle to database"""
        if not self.is_connected():
            return None
            
        try:
            data = {
                "vehicle_type": vehicle_type,
                "lane": lane,
                "detected_at": datetime.utcnow().isoformat()
            }
            response = self.supabase.table("vehicles").insert(data).execute()
            self.logger.info(f"Vehicle saved: {response.data[0]['vehicle_id']}")
            return response.data[0]['vehicle_id']
        except Exception as e:
            self.logger.error(f"Error saving vehicle: {e}")
            return None
    
    # Violation Operations
    def save_violation(self, vehicle_id: str, lane: int, 
                      violation_type: str = "Red Light Violation", 
                      source: str = "SYSTEM",
                      image_url: str = None) -> Optional[str]:
        """Save traffic violation"""
        if not self.is_connected():
            return None
            
        try:
            # Only use properly formatted UUIDs for vehicle_id or None
            if vehicle_id == "SYS-DETECTION" or vehicle_id == "AI_SYSTEM":
                vehicle_id = None
                
            data = {
                "vehicle_id": vehicle_id,
                "violation_type": violation_type,
                "lane": lane,
                "source": source,
                "created_at": datetime.utcnow().isoformat()
            }
            if image_url:
                data["image_url"] = image_url
                
            try:
                response = self.supabase.table("violations").insert(data).execute()
            except Exception as e:
                error_str = str(e).lower()
                if "could not find the 'image_url' column" in error_str or "image_url" in error_str:
                    self.logger.warning("Supabase 'image_url' schema cache error detected. Retrying insertion without 'image_url' to avoid dropping the log...")
                    if "image_url" in data:
                        del data["image_url"]
                    response = self.supabase.table("violations").insert(data).execute()
                else:
                    raise e
                    
            self.save_system_log("VIOLATION_DETECTED", f"{violation_type} on lane {lane}")
            return response.data[0]['violation_id']
        except Exception as e:
            self.logger.error(f"Error saving violation: {e}")
            return None
    
    def get_recent_violations(self, limit: int = 50) -> List[Dict]:
        """Get recent violations"""
        try:
            response = self.supabase.table("violations")\
                .select("*")\
                .order("created_at", desc=True)\
                .limit(limit)\
                .execute()
            return response.data
        except Exception as e:
            self.logger.error(f"Error fetching violations: {e}")
            return []

    def get_vehicle_types(self, vehicle_ids: List[str]) -> Dict[str, str]:
        """Fetch stored classes for vehicles referenced by violation records."""
        if not self.is_connected() or not vehicle_ids:
            return {}
        try:
            response = self.supabase.table("vehicles")\
                .select("vehicle_id, vehicle_type")\
                .in_("vehicle_id", list(set(vehicle_ids)))\
                .execute()
            return {
                str(row["vehicle_id"]): row["vehicle_type"]
                for row in response.data or []
                if row.get("vehicle_id") and row.get("vehicle_type")
            }
        except Exception as error:
            self.logger.error(f"Error fetching vehicle types: {error}")
            return {}

    def clear_violations(self) -> bool:
        """Clear all violations from the database"""
        if not self.is_connected():
            return False
        try:
            self.supabase.table("violations").delete().neq("violation_id", "00000000-0000-0000-0000-000000000000").execute()
            self.logger.info("Cleared all violations")
            return True
        except Exception as e:
            self.logger.error(f"Error clearing violations: {e}")
            return False
            
    # Accident Operations
    def save_accident(self, lane: int, severity: str = "Moderate", 
                     detection_type: str = "SYSTEM", 
                     description: str = "", 
                     reported_by: str = None,
                     image_url: str = None) -> Optional[str]:
        """Save accident detection"""
        try:
            # Ensure severity case matches CHECK constraint
            severity = severity.capitalize() 
            if severity not in ['Minor', 'Moderate', 'Severe']:
                severity = 'Moderate'
            
            data = {
                "lane": lane,
                "severity": severity,
                "detection_type": detection_type,
                "description": description,
                "status": "pending",
                "created_at": datetime.utcnow().isoformat()
            }
            if image_url:
                data["image_url"] = image_url

            try:
                response = self.supabase.table("accidents").insert(data).execute()
            except Exception as e:
                error_str = str(e).lower()
                if "could not find the 'image_url' column" in error_str or "image_url" in error_str:
                    self.logger.warning("Supabase 'image_url' schema cache error detected for accidents. Retrying without image_url...")
                    if "image_url" in data:
                        del data["image_url"]
                    response = self.supabase.table("accidents").insert(data).execute()
                else:
                    raise e
            self.save_system_log("ACCIDENT_DETECTED", f"Accident on lane {lane} - {severity}")
            return response.data[0]['accident_id']
        except Exception as e:
            self.logger.error(f"Error saving accident: {e}")
            return None
    
    def get_recent_accidents(self, limit: int = 50) -> List[Dict]:
        """Get recent accidents"""
        try:
            response = self.supabase.table("accidents")\
                .select("*")\
                .order("created_at", desc=True)\
                .limit(limit)\
                .execute()
            return response.data
        except Exception as e:
            self.logger.error(f"Error fetching accidents: {e}")
            return []
            
    def clear_accidents(self) -> bool:
        """Clear all accidents from the database"""
        if not self.is_connected():
            return False
        try:
            self.supabase.table("accidents").delete().neq("accident_id", "00000000-0000-0000-0000-000000000000").execute()
            self.logger.info("Cleared all accidents")
            return True
        except Exception as e:
            self.logger.error(f"Error clearing accidents: {e}")
            return False
            
    def get_accident_stats(self, hours: int = 24) -> Dict[str, Any]:
        """Get accident statistics"""
        try:
            response = self.supabase.table("accidents")\
                .select("*")\
                .gte("created_at", f"now() - interval '{hours} hours'")\
                .execute()
            
            accidents = response.data
            stats = {
                "total": len(accidents),
                "by_severity": {
                    "Minor": len([a for a in accidents if a['severity'] == 'Minor']),
                    "Moderate": len([a for a in accidents if a['severity'] == 'Moderate']),
                    "Severe": len([a for a in accidents if a['severity'] == 'Severe'])
                },
                "by_type": {
                    "SYSTEM": len([a for a in accidents if a['detection_type'] == 'SYSTEM']),
                    "MANUAL": len([a for a in accidents if a['detection_type'] == 'MANUAL'])
                }
            }
            return stats
        except Exception as e:
            self.logger.error(f"Error fetching accident stats: {e}")
            return {}
    
    # Emergency Operations
    def log_emergency_event(self, vehicle_type: str, lane: int, 
                           action_taken: str) -> Optional[str]:
        """Log emergency vehicle prioritization"""
        try:
            data = {
                "vehicle_type": vehicle_type,
                "lane": lane,
                "action_taken": action_taken,
                "created_at": datetime.utcnow().isoformat()
            }
            response = self.supabase.table("emergency_events").insert(data).execute()
            return response.data[0]['event_id']
        except Exception as e:
            self.logger.error(f"Error logging emergency: {e}")
            return None
    
    # Issue Reporting
    _REPORT_IMAGES_MARKER = '\n\n[Optiflow report images v1]\n'
    _REPORT_ATTACHMENT_PREFIXES = (
        'data:image/jpeg;base64,',
        'data:image/png;base64,',
        'data:image/webp;base64,',
        'data:application/pdf;base64,',
    )

    @classmethod
    def _decode_report_images(cls, row):
        """Read attachments saved on databases predating the images column."""
        row = dict(row)
        description = row.get('description') or ''
        text, marker, encoded = description.rpartition(cls._REPORT_IMAGES_MARKER)
        if marker:
            try:
                images = json.loads(encoded)
                if isinstance(images, list) and all(
                        isinstance(item, dict) and isinstance(item.get('name'), str)
                        and isinstance(item.get('data'), str)
                        and item['data'].startswith(cls._REPORT_ATTACHMENT_PREFIXES) for item in images):
                    row['description'] = text
                    if not row.get('images'):
                        row['images'] = images
            except (ValueError, TypeError):
                pass
        return row

    def create_report(self, title: str, description: str, priority: str, 
                     author_id: str = None, author_name: str = "Anonymous",
                     images: Optional[List[Dict]] = None) -> bool:
        """Create a new issue report"""
        self.last_report_error = ''
        try:
            data = {
                "title": title,
                "description": description,
                "priority": priority,
                "status": "Open",
                "author_id": author_id,
                "author_name": author_name,
                "created_at": datetime.utcnow().isoformat()
            }
            if images:
                data['images'] = images
            try:
                self.supabase.table("reports").insert(data).execute()
            except Exception as error:
                # Only retry an explicit missing-column response: never discard
                # attachments or retry ambiguous network/permission failures.
                message = str(error).lower()
                if not images or 'images' not in message or not (
                        'PGRST204' == getattr(error, 'code', None) or
                        'could not find' in message and 'column' in message or
                        'column' in message and 'does not exist' in message):
                    raise
                data.pop('images')
                data['description'] = description + self._REPORT_IMAGES_MARKER + json.dumps(images)
                self.supabase.table("reports").insert(data).execute()
            self.save_system_log("REPORT_CREATED", f"New report: {title}")
            return True
        except Exception as e:
            self.last_report_error = str(e)
            self.logger.error(f"Error creating report: {e}")
            return False

    def get_all_reports(self) -> List[Dict]:
        """Get all issue reports"""
        try:
            response = self.supabase.table("reports")\
                .select("*")\
                .order("created_at", desc=True)\
                .execute()
            return [self._decode_report_images(row) for row in (response.data or [])]
        except Exception as e:
            self.logger.error(f"Error fetching reports: {e}")
            return []

    def get_report(self, report_id: str) -> Optional[Dict]:
        """Get specific report details"""
        try:
            response = self.supabase.table("reports")\
                .select("*")\
                .eq("report_id", report_id)\
                .execute()
            return self._decode_report_images(response.data[0]) if response.data else None
        except Exception as e:
            self.logger.error(f"Error fetching report: {e}")
            return None

    # System Logs
    def save_system_log(self, event_type: str, description: str) -> None:
        """Save system log entry"""
        try:
            data = {
                "event_type": event_type,
                "description": description,
                "created_at": datetime.utcnow().isoformat()
            }
            self.supabase.table("system_logs").insert(data).execute()
        except Exception as e:
            self.logger.error(f"Error saving log: {e}")
    
    # ==================== USER MANAGEMENT ====================

    def approval_schema_ready(self):
        if not self.is_connected():
            return False
        try:
            self.supabase.table('users').select(
                'approval_status,is_active,reviewed_by,reviewed_at,rejection_reason').limit(1).execute()
            return True
        except Exception:
            self.logger.warning('Account approval schema is unavailable; registration is blocked')
            return False
    
    def create_user(self, first_name: str, last_name: str, username: str, email: str, password_hash: str, 
                   role: str = "operator", is_active: bool = False,
                   approval_status: str = 'pending') -> tuple[Optional[str], Optional[str]]:
        """Create a new user account. Returns (user_id, error_message)"""
        if not self.is_connected():
            return None, "Database not connected"
        if approval_status not in ('pending', 'approved', 'rejected'):
            return None, 'Invalid approval status'
            
        try:
            # Check if user already exists
            existing = self.supabase.table("users")\
                .select("user_id")\
                .eq("username", username)\
                .execute()
            
            if existing.data:
                self.logger.warning(f"User {username} already exists")
                return None, f"User '{username}' already exists"
            
            data = {
                "first_name": first_name,
                "last_name": last_name,
                "username": username,
                "email": email,
                "password_hash": password_hash,
                "role": role,
                "approval_status": approval_status,
                "is_active": bool(is_active) if approval_status == 'approved' else False
            }
            response = self.supabase.table("users").insert(data).execute()
            self.logger.info(f"User created: {username}")
            return response.data[0]['user_id'], None
        except Exception as e:
            self.logger.error(f"Error creating user: {e}")
            # Try to extract a friendly error message
            msg = str(e)
            if any(column in msg for column in ('approval_status', 'is_active')):
                return None, 'Account approval needs the database migration migrations/20260930_user_approval.sql. Ask the administrator to apply it.'
            # Handle postgrest error format
            if hasattr(e, 'details') and e.details: # type: ignore
                msg = str(e.details) # type: ignore
            elif hasattr(e, 'message') and e.message: # type: ignore
                msg = e.message # type: ignore
            elif hasattr(e, 'code') and e.code:
                 msg = f"Database Error ({e.code})"
            
            return None, msg
    
    def authenticate_user(self, username: str, password_hash: str) -> Optional[Dict]:
        """Return only credentials with approved, active access."""
        from dashboard.models.user import User
        user = self.check_user_credentials(username, password_hash)
        return user if user and User.can_sign_in(user) else None

    def check_user_credentials(self, username: str, password_hash: str) -> Optional[Dict]:
        """Check credentials without granting access; caller must check approval."""
        if not self.is_connected():
            return None
            
        try:
            response = self.supabase.table("users")\
                .select("*")\
                .eq("username", username)\
                .execute()
            
            if not response.data:
                self.logger.warning(f"User not found: {username}")
                return None
            
            user = response.data[0]
            if user['password_hash'] != password_hash:
                self.logger.warning(f"Invalid password for user: {username}")
                return None
            
            return user
        except Exception as e:
            self.logger.error(f"Error authenticating user: {e}")
            return None
    
    def get_user_by_username(self, username: str) -> Optional[Dict]:
        """Get user by username"""
        try:
            response = self.supabase.table("users")\
                .select("*")\
                .eq("username", username)\
                .execute()
            
            return response.data[0] if response.data else None
        except Exception as e:
            self.logger.error(f"Error fetching user: {e}")
            return None
    
    def get_user_by_id(self, user_id: str) -> Optional[Dict]:
        """Get user by ID"""
        try:
            response = self.supabase.table("users")\
                .select("*")\
                .eq("user_id", user_id)\
                .execute()
            
            return response.data[0] if response.data else None
        except Exception as e:
            self.logger.error(f"Error fetching user: {e}")
            return None
    
    def get_all_users(self) -> List[Dict]:
        """Get all users (admin only)"""
        try:
            response = self.supabase.table("users")\
                .select("*")\
                .order("created_at", desc=True)\
                .execute()
            
            return response.data
        except Exception as e:
            self.logger.error(f"Error fetching users: {e}")
            return []

    def update_incident_workflow(self, incident_id, expected_version, actor_id, action, value, note):
        """Write state and audit history in one optimistic, conditional update."""
        from dashboard.models.incident_workflow import workflow_change
        actor = self.get_user_by_id(actor_id)
        if not actor:
            raise ValueError('Cannot verify your account. Reconnect and sign in again.')
        try:
            result = self.supabase.table('accidents').select('*').eq('accident_id', incident_id).execute()
            if not result.data:
                raise ValueError('The incident no longer exists. Refresh the list.')
            row = result.data[0]
            if 'workflow_version' not in row:
                raise ValueError('Apply migrations/20260930_incident_workflow.sql in Supabase SQL Editor first.')
            if row['workflow_version'] != expected_version:
                raise ValueError('Another person updated this incident. Refresh and review the latest state.')
            data = workflow_change(row, actor, action, value, note)
            result = self.supabase.table('accidents').update(data).eq('accident_id', incident_id)\
                .eq('workflow_version', expected_version).execute()
            if not result.data:
                raise ValueError('The incident changed while saving. Refresh before trying again.')
            return result.data[0]
        except ValueError:
            raise
        except Exception as error:
            self.logger.exception('Incident workflow update failed')
            raise ValueError('Could not save the incident update. Check connectivity and the incident-workflow migration.') from error

    def review_user(self, user_id, reviewer_id, decision, reason=''):
        """Review a still-pending account; don't overwrite another admin's decision."""
        from dashboard.models.user import User
        from datetime import timezone
        if decision not in ('approved', 'rejected') or user_id == reviewer_id:
            return False
        reviewer = self.get_user_by_id(reviewer_id)
        if not reviewer or reviewer.get('role') != 'admin' or not User.can_sign_in(reviewer):
            return False
        if decision == 'rejected' and not reason.strip():
            return False
        try:
            data = {'approval_status': decision, 'is_active': decision == 'approved',
                    'reviewed_by': reviewer_id, 'reviewed_at': datetime.now(timezone.utc).isoformat(),
                    'rejection_reason': reason.strip()[:500] if decision == 'rejected' else None}
            response = self.supabase.table('users').update(data).eq('user_id', user_id)\
                .eq('approval_status', 'pending').execute()
            return bool(response.data)
        except Exception:
            self.logger.exception('Could not review account approval')
            return False
    
    def update_user(self, user_id: str, **kwargs) -> bool:
        """Update user information"""
        if not self.is_connected():
            return False
            
        try:
            # Filter out user_id from kwargs
            update_data = {k: v for k, v in kwargs.items() if k not in ['user_id']}
            
            response = self.supabase.table("users")\
                .update(update_data)\
                .eq("user_id", user_id)\
                .execute()
            
            self.logger.info(f"User updated: {user_id}")
            return bool(response.data)
        except Exception as e:
            self.logger.error(f"Error updating user: {e}")
            return False
    
    def delete_user(self, user_id: str) -> bool:
        """Delete user account"""
        try:
            response = self.supabase.table("users")\
                .delete()\
                .eq("user_id", user_id)\
                .execute()
            
            self.logger.info(f"User deleted: {user_id}")
            return True
        except Exception as e:
            self.logger.error(f"Error deleting user: {e}")
            return False
    
    def check_username_available(self, username: str) -> bool:
        """Check if username is available"""
        try:
            response = self.supabase.table("users")\
                .select("user_id")\
                .eq("username", username)\
                .execute()
            
            return len(response.data) == 0
        except Exception as e:
            self.logger.error(f"Error checking username: {e}")
            return False
    
    def check_email_available(self, email: str) -> bool:
        """Check if email is available"""
        try:
            response = self.supabase.table("users")\
                .select("user_id")\
                .eq("email", email)\
                .execute()
            
            return len(response.data) == 0
        except Exception as e:
            self.logger.error(f"Error checking email: {e}")
            return False
