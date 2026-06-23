// Core entities for a delivery system
enum DeliveryStatus {
  PENDING = 'PENDING',
  ASSIGNING_DRIVER = 'ASSIGNING_DRIVER',
  PICKED_UP = 'PICKED_UP',
  IN_TRANSIT = 'IN_TRANSIT',
  ARRIVED = 'ARRIVED',
  COMPLETED = 'COMPLETED',
  CANCELLED = 'CANCELLED'
}

interface Location {
  latitude: number;
  longitude: number;
  timestamp: number;
}

interface DeliveryTask {
  id: string;
  orderId: string;
  customerId: string;
  driverId?: string;
  merchantId: string;
  pickupLocation: Location;
  dropoffLocation: Location;
  status: DeliveryStatus;
  estimatedArrivalTime?: Date;
}
// Simplified Driver Assignment Logic
class DispatchService {
  private readonly RADIUS_KM = 5;

  async assignDriverToDelivery(deliveryId: string) {
    const delivery = await this.db.deliveries.findById(deliveryId);
    
    // 1. Find nearby available drivers using Geo-spatial queries (PostGIS/Redis Geo)
    const nearbyDrivers = await this.geoService.findNearbyDrivers(
      delivery.pickupLocation,
      this.RADIUS_KM
    );

    if (nearbyDrivers.length === 0) {
      return this.retryAssignment(deliveryId);
    }

    // 2. Filter by status and vehicle type
    const availableDrivers = nearbyDrivers.filter(driver => driver.isOnline && !driver.currentTaskId);

    // 3. Notify drivers (First-to-accept or Batching algorithm)
    for (const driver of availableDrivers) {
      await this.notificationService.sendPickupRequest(driver.id, deliveryId);
    }
  }
}
