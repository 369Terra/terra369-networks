import numpy as np
import scipy.io.wavfile as wav
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad
import hashlib
import random
from reedsolo import RSCodec, ReedSolomonError

class SonicSecureProtocol:
    """
    Audio-based Secure Communication Prototype
    Combines AES-256, Reed-Solomon, Convolutional Code + Viterbi, and frequency hopping.
    Educational / Experimental use only.
    """
    def __init__(self, passphrase="default_secure_passphrase_2026"):
        hasher = hashlib.sha256()
        hasher.update(passphrase.encode('utf-8'))
        self.key = hasher.digest()
        self.sample_rate = 44100
        self.rs = RSCodec(32)  # Strong outer code
        # Barker code for synchronization
        self.preamble_barker = [1, 1, 1, -1, -1, -1, 1, -1, -1, 1, -1]

    def _generate_csprng_frequencies(self, num_bits):
        """Deterministic frequency hopping sequence"""
        state = int(hashlib.sha256(self.key).hexdigest()[:16], 16)
        random.seed(state)
        bases = [369.0, 618.0, 999.0, 1332.0, 1665.0]
        return [random.choice(bases) for _ in range(num_bits)]

    def _convolutional_encode(self, bits):
        """Rate 1/2, constraint length 3 convolutional encoder"""
        state = [0, 0, 0]
        encoded_bits = []
        for bit in bits:
            state = [bit] + state[:2]
            g1 = (state[0] + state[1] + state[2]) % 2
            g2 = (state[0] + state[2]) % 2
            encoded_bits.extend([g1, g2])
        return encoded_bits

    def _viterbi_decode(self, encoded_bits):
        """Simplified hard-decision Viterbi decoder"""
        num_states = 4
        transitions = {
            0: {0: (0, 0, 0), 1: (2, 1, 1)},
            1: {0: (0, 1, 1), 1: (2, 0, 0)},
            2: {0: (1, 1, 0), 1: (3, 0, 1)},
            3: {0: (1, 0, 1), 1: (3, 1, 0)}
        }
        path_metrics = {0: 0, 1: float('inf'), 2: float('inf'), 3: float('inf')}
        paths = {0: [], 1: [], 2: [], 3: []}
       
        for step in range(0, len(encoded_bits) - 1, 2):
            obs_g1 = encoded_bits[step]
            obs_g2 = encoded_bits[step + 1]
           
            new_path_metrics = {s: float('inf') for s in range(num_states)}
            new_paths = {s: [] for s in range(num_states)}
           
            for curr_state, metric in path_metrics.items():
                if metric == float('inf'):
                    continue
                for input_bit, (next_state, exp_g1, exp_g2) in transitions[curr_state].items():
                    cost = (obs_g1 != exp_g1) + (obs_g2 != exp_g2)
                    total_cost = metric + cost
                    if total_cost < new_path_metrics[next_state]:
                        new_path_metrics[next_state] = total_cost
                        new_paths[next_state] = paths[curr_state] + [input_bit]
                       
            path_metrics = new_path_metrics
            paths = new_paths
       
        best_state = min(path_metrics, key=path_metrics.get)
        return paths[best_state]

    def encode_to_audio(self, plain_text: str, filename: str = "secure_audio.wav"):
        """Encode message to audio file"""
        # AES encryption
        cipher = AES.new(self.key, AES.MODE_CBC, iv=self.key[:16])
        encrypted_bytes = cipher.encrypt(pad(plain_text.encode('utf-8'), AES.block_size))
       
        # RS outer code
        rs_encoded_bytes = self.rs.encode(encrypted_bytes)
        binary_str = ''.join(format(b, '08b') for b in rs_encoded_bytes)
        payload_bits = [int(b) for b in binary_str]
       
        # Convolutional inner code
        encoded_bits = self._convolutional_encode(payload_bits)
       
        bit_duration = 0.05
        t = np.linspace(0, bit_duration, int(self.sample_rate * bit_duration), endpoint=False)
        audio_signal = np.array([], dtype=np.float32)
       
        # Barker preamble for synchronization
        for sync_bit in self.preamble_barker:
            freq = 2000.0 if sync_bit > 0 else 1000.0
            wave = np.sin(2 * np.pi * freq * t)
            audio_signal = np.append(audio_signal, wave)
       
        # Data payload with frequency hopping
        hop_frequencies = self._generate_csprng_frequencies(len(encoded_bits))
        for idx, bit in enumerate(encoded_bits):
            freq_base = hop_frequencies[idx]
            freq = freq_base if bit == 0 else freq_base * 1.618
            wave = np.sin(2 * np.pi * freq * t + 0.05 * np.cos(2 * np.pi * 6 * t))
            audio_signal = np.append(audio_signal, wave)
       
        audio_signal = np.clip(audio_signal, -1.0, 1.0)
        wav.write(filename, self.sample_rate, (audio_signal * 32767).astype(np.int16))
        print(f"Encoded to {filename}")
        return len(encoded_bits)

    def decode_from_audio(self, filename: str, total_encoded_bits: int, inject_noise: bool = False):
        """Decode from audio file"""
        sample_rate, audio_data = wav.read(filename)
        audio_data = audio_data.astype(np.float32) / 32767.0
       
        if inject_noise:
            noise = np.random.normal(0, 0.3, audio_data.shape)
            audio_data += noise
       
        bit_duration = 0.05
        samples_per_bit = int(sample_rate * bit_duration)
       
        # Skip preamble (in real implementation, use correlation to find it)
        preamble_length = len(self.preamble_barker) * samples_per_bit
        payload_start = preamble_length
       
        hop_frequencies = self._generate_csprng_frequencies(total_encoded_bits)
        demodulated_bits = []
       
        for i in range(total_encoded_bits):
            start = payload_start + i * samples_per_bit
            segment = audio_data[start:start + samples_per_bit]
            if len(segment) < samples_per_bit // 2:
                break
               
            window = np.hanning(len(segment))
            fft_result = np.abs(np.fft.fft(segment * window))
            freqs = np.fft.fftfreq(len(segment), 1.0 / sample_rate)
           
            pos_mask = freqs >= 0
            dominant = freqs[pos_mask][np.argmax(fft_result[pos_mask])]
           
            freq_base = hop_frequencies[i]
            if abs(dominant - freq_base) < abs(dominant - freq_base * 1.618):
                demodulated_bits.append(0)
            else:
                demodulated_bits.append(1)
       
        # Viterbi decoding
        viterbi_decoded = self._viterbi_decode(demodulated_bits)
       
        # Convert to bytes
        binary_str = "".join(map(str, viterbi_decoded))
        byte_list = bytearray(int(binary_str[i:i+8], 2) for i in range(0, len(binary_str) - 7, 8))
       
        try:
            rs_decoded = self.rs.decode(bytes(byte_list))[0]
            cipher = AES.new(self.key, AES.MODE_CBC, iv=self.key[:16])
            plain = unpad(cipher.decrypt(rs_decoded), AES.block_size)
            return plain.decode('utf-8'), "Decoding successful"
        except Exception as e:
            return None, f"Decoding failed: {str(e)}"


# Demo
if __name__ == "__main__":
    protocol = SonicSecureProtocol()
    message = "Secure test message for audio channel - 2026."
    
    total_bits = protocol.encode_to_audio(message)
    restored, status = protocol.decode_from_audio("secure_audio.wav", total_bits, inject_noise=True)
    
    print("\nStatus:", status)
    print("Restored:", restored)