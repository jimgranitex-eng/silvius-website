import os
# Enable simulation for this process
os.environ['SIMULATE_DELIVERY'] = '1'

# Import app and call delivery helper
from app import delivery_agent_send

if __name__ == '__main__':
    ok = delivery_agent_send('uubjin@gmail.com', 'Simulated Welcome', '<p>This is a simulated welcome email.</p>')
    print('Simulated delivery result:', ok)
