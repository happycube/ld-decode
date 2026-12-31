"""Filter and FFT design / application helpers.

Originally split out of utils.py, which now only re-exports it.
"""

import math
from math import tau

import numpy as np
import scipy.signal as sps
from numba import njit

from .dsp import nb_round


# Essential (or at least useful) standalone routines

# https://stackoverflow.com/questions/20924085/python-conversion-between-coordinates
def polar2z(r, θ):
    return r * np.exp(1j * θ)


def emphasis_iir(t1, t2, fs):
    """Generate an IIR filter for 6dB/octave pre-emphasis (t1 > t2) or
    de-emphasis (t1 < t2), given time constants for the two corners."""

    # Convert time constants to frequencies, and pre-warp for bilinear transform
    w1 = 2 * fs * np.tan((1 / t1) / (2 * fs))
    w2 = 2 * fs * np.tan((1 / t2) / (2 * fs))

    # Zero at t1, pole at t2
    tf_b, tf_a = sps.zpk2tf([-w1], [-w2], w2 / w1)
    rv = sps.bilinear(tf_b, tf_a, fs)

    return rv


# This converts a regular B, A filter to an FFT of our selected block length
def filtfft(filt, blocklen):
    return sps.freqz(filt[0], filt[1], blocklen, whole=1)[1]


@njit(cache=True)
def inrange(a, mi, ma):
    return (a >= mi) & (a <= ma)


def sqsum(cmplx):
    return np.abs(cmplx)


@njit(cache=True, nogil=True)
def calczc_findfirst(data, target, rising):
    if rising:
        for i in range(1, len(data)):
            if data[i - 1] < target and data[i] >= target:
                return i

        return None
    else:
        for i in range(1, len(data)):
            if data[i - 1] > target and data[i] <= target:
                return i

        return None


@njit(cache=True, nogil=True)
def calczc_do(data, _start_offset, target, edge=0, count=16):
    start_offset = int(_start_offset)
    icount = int(count + 1)

    if edge == 0:  # capture rising or falling edge
        if data[start_offset] < target:
            edge = 1
        else:
            edge = -1

    loc = calczc_findfirst(
        data[start_offset : start_offset + icount], target, edge == 1
    )

    if loc is None:
        return None

    x = start_offset + loc
    a = data[x - 1] - target
    b = data[x] - target

    if b - a != 0:
        y = -a / (-a + b)
    else:
        # Flat across the crossing: take the earlier sample.
        y = 0

    return x - 1 + y


def calczc(data, _start_offset, target, edge=0, count=16, reverse=False):
    """ edge:  -1 falling, 0 either, 1 rising """
    if reverse:
        # Instead of actually implementing this in reverse, use numpy to flip data
        rev_zc = calczc_do(data[_start_offset::-1], 0, target, edge, count)
        if rev_zc is None:
            return None

        return _start_offset - rev_zc

    return calczc_do(data, _start_offset, target, edge, count)


# copied from vhs-decode

def gen_bpf_supergauss(freq_low, freq_high, order, nyquist_hz, block_len):
    """Super-gaussian band-pass over a full block_len FFT, conjugate-
    symmetric like the spectrum of a real signal: bins 0..N/2 run from DC
    to Nyquist, and bin N-k mirrors bin k."""
    sg = supergauss(
        np.linspace(0, nyquist_hz, block_len // 2 + 1),
        freq_high - freq_low,
        order,
        (freq_high + freq_low) / 2.0,
    )

    return np.concatenate([sg, np.flip(sg[1:-1])])


def supergauss(x, freq, order=1, centerfreq=0):
    return np.exp(
        -2
        * np.power(
            (2 * (x - centerfreq) * (math.log(2.0) / 2.0) ** (1 / (2 * order))) / freq,
            2 * order,
        )
    )


# Shamelessly based on https://github.com/scipy/scipy/blob/v1.6.0/scipy/signal/signaltools.py#L2264-2267
# ... and intended for real FFT, but seems fine with complex as well ;)
def build_hilbert(fft_size):
    if (fft_size // 2) - (fft_size / 2) != 0:
        raise Exception("build_hilbert: must have even fft_size")

    output = np.zeros(fft_size)
    output[0] = output[fft_size // 2] = 1
    output[1 : fft_size // 2] = 2

    return output


@njit(cache=True, nogil=True)
def unwrap_hilbert(hilbert, freq_hz):
    """Recover the instantaneous frequency (Hz, in the range [0, freq_hz)) of an
    analytic (complex) signal.

    Conjugate-product FM discriminator: the per-sample phase increment is taken
    as the argument of hilbert[n] * conj(hilbert[n-1]).  arctan2 returns that
    increment already wrapped into (-pi, pi], so there is no need for the
    np.unwrap() pass nor the subsequent re-wrap "fixangles" clamp that the
    previous implementation depended on.

    On well-behaved data this is numerically equivalent to the old
    angle-difference + unwrap method, but it is local: a single corrupted sample
    only disturbs its own increment instead of being propagated forward by
    np.unwrap().  It is also fully numba-jittable (the old deprecation path ran
    np.unwrap outside numba) and uses a single arctan2 pass instead of an
    arctan2 pass plus an unwrap pass plus the clamp loops.
    """
    out = np.empty(len(hilbert), dtype=np.float64)
    out[0] = 0.0

    # phase increment between consecutive samples = arg(z[n] * conj(z[n-1]))
    prod = hilbert[1:] * np.conj(hilbert[:-1])
    d = np.arctan2(prod.imag, prod.real)

    # preserve the historical [0, tau) convention (positive frequencies only)
    out[1:] = np.where(d < 0.0, d + tau, d)

    return out * (freq_hz / tau)


@njit(cache=True, nogil=True)
def image_cancel_moments(x, start, stop):
    """sum(x**m) over the kept samples, m = 0..6: the cubic fit's Gram
    matrix is G[i, j] = M[i + j]."""
    M = np.zeros(7, dtype=np.float64)
    for t in range(start, stop):
        xt = float(x[t])
        x2 = xt * xt
        x3 = x2 * xt
        M[0] += 1.0
        M[1] += xt
        M[2] += x2
        M[3] += x3
        M[4] += x2 * x2
        M[5] += x2 * x3
        M[6] += x3 * x3
    return M


@njit(cache=True, nogil=True, fastmath=True)
def image_cancel_project(sig, pv, a, afloor, x, start, stop, e1, e2):
    """One pass of the PAL audio image canceller's cubic fit for one carrier.

    p[t] = pv[t] * conj(a[t]) / max(|a[t]|, afloor): the image line's
    phase (video carrier less audio carrier), stored for the line pass.
    Over the kept samples [start, stop) it forms z = sig * conj(p) and
    accumulates, in float64, the projections of z, z*e1 and z*e2 (e1, e2
    the off-frequency control rotations over the kept span) onto 1, x,
    x**2, x**3.  Returns p and y[3, 4].

    Written in real arithmetic on the arrays' float32 views, with the
    rotations passed in rather than generated by recurrence, so that no
    value is carried from one sample to the next but the sums: that is
    what lets the loops vectorise (fastmath allows the sums to be
    reassociated; they are float64, so the order costs nothing visible).
    """
    L = len(sig)
    p = np.empty(L, dtype=np.complex64)
    sr = sig.view(np.float32)
    vr = pv.view(np.float32)
    ar = a.view(np.float32)
    pr = p.view(np.float32)
    er1 = e1.view(np.float32)
    er2 = e2.view(np.float32)
    fl2 = np.float32(afloor) * np.float32(afloor)
    for t in range(L):
        are = ar[2 * t]
        aim = ar[2 * t + 1]
        inv = np.float32(1.0) / np.sqrt(max(are * are + aim * aim, fl2))
        vre = vr[2 * t]
        vim = vr[2 * t + 1]
        pr[2 * t] = (vre * are + vim * aim) * inv
        pr[2 * t + 1] = (vim * are - vre * aim) * inv
    a0r = a0i = a1r = a1i = a2r = a2i = a3r = a3i = 0.0
    b0r = b0i = b1r = b1i = b2r = b2i = b3r = b3i = 0.0
    c0r = c0i = c1r = c1i = c2r = c2i = c3r = c3i = 0.0
    for t in range(start, stop):
        j = t - start
        pre = float(pr[2 * t])
        pim = float(pr[2 * t + 1])
        sre = float(sr[2 * t])
        sim = float(sr[2 * t + 1])
        zr = sre * pre + sim * pim
        zi = sim * pre - sre * pim
        xt = float(x[t])
        x2 = xt * xt
        x3 = x2 * xt
        a0r += zr
        a0i += zi
        a1r += xt * zr
        a1i += xt * zi
        a2r += x2 * zr
        a2i += x2 * zi
        a3r += x3 * zr
        a3i += x3 * zi
        e1r = float(er1[2 * j])
        e1i = float(er1[2 * j + 1])
        z1r = zr * e1r - zi * e1i
        z1i = zr * e1i + zi * e1r
        b0r += z1r
        b0i += z1i
        b1r += xt * z1r
        b1i += xt * z1i
        b2r += x2 * z1r
        b2i += x2 * z1i
        b3r += x3 * z1r
        b3i += x3 * z1i
        e2r = float(er2[2 * j])
        e2i = float(er2[2 * j + 1])
        z2r = zr * e2r - zi * e2i
        z2i = zr * e2i + zi * e2r
        c0r += z2r
        c0i += z2i
        c1r += xt * z2r
        c1i += xt * z2i
        c2r += x2 * z2r
        c2i += x2 * z2i
        c3r += x3 * z2r
        c3i += x3 * z2i
    y = np.empty((3, 4), dtype=np.complex128)
    y[0, 0] = complex(a0r, a0i)
    y[0, 1] = complex(a1r, a1i)
    y[0, 2] = complex(a2r, a2i)
    y[0, 3] = complex(a3r, a3i)
    y[1, 0] = complex(b0r, b0i)
    y[1, 1] = complex(b1r, b1i)
    y[1, 2] = complex(b2r, b2i)
    y[1, 3] = complex(b3r, b3i)
    y[2, 0] = complex(c0r, c0i)
    y[2, 1] = complex(c1r, c1i)
    y[2, 2] = complex(c2r, c2i)
    y[2, 3] = complex(c3r, c3i)
    return p, y


@njit(cache=True, nogil=True, fastmath=True)
def image_cancel_line(sig, total, p, x, cg):
    """line = (sum_k cg[k] x**k) * p for a cubic, by Horner;
    sig -= line, total += Re line.  Real arithmetic on float32 views."""
    c0r = cg[0].real
    c0i = cg[0].imag
    c1r = cg[1].real
    c1i = cg[1].imag
    c2r = cg[2].real
    c2i = cg[2].imag
    c3r = cg[3].real
    c3i = cg[3].imag
    sr = sig.view(np.float32)
    pr = p.view(np.float32)
    for t in range(len(sig)):
        xt = float(x[t])
        wr = ((c3r * xt + c2r) * xt + c1r) * xt + c0r
        wi = ((c3i * xt + c2i) * xt + c1i) * xt + c0i
        pre = float(pr[2 * t])
        pim = float(pr[2 * t + 1])
        lr = wr * pre - wi * pim
        li = wr * pim + wi * pre
        sr[2 * t] -= lr
        sr[2 * t + 1] -= li
        total[t] += lr


@njit(cache=True, nogil=True, fastmath=True)
def efm_image_project(sig, pv, efm, lag, x, start, stop, limit2, e1, e2):
    """One pass of the PAL EFM image canceller's fit.

    The basis is q[k, m][t] = pv[t] * conj(efm[t - d_k]) * x[t]**m, d_k in
    (-lag, 0, lag) and m = 0..2: the EFM's image about the video carrier
    pv (unit phasor), through a three-tap filter whose taps follow the video
    level x.  Over the kept samples [start, stop) whose |sig|**2 is at most
    limit2 (a dropout's burst would otherwise steer the whole block's fit)
    it accumulates the projections of sig, and of sig turned by the
    off-frequency control rotations e1 and e2, onto that basis, and the
    basis' Gram matrix.  Returns y[3, 9] and G[9, 9], index 3 * k + m.

    |pv| = 1, so the Gram matrix is the EFM's own covariance between taps
    weighted by x**(m + n), and is the same for the controls.  Real
    arithmetic on float32 views, as image_cancel_project.
    """
    L = len(sig)
    sr = sig.view(np.float32)
    vr = pv.view(np.float32)
    er = efm.view(np.float32)
    r1 = e1.view(np.float32)
    r2 = e2.view(np.float32)
    n = stop - start
    # u = sig * conj(pv), and its two controls, with the outliers zeroed.
    u = np.zeros((6, n), dtype=np.float32)
    keep = np.zeros(n, dtype=np.float32)
    for j in range(n):
        t = start + j
        a, b = sr[2 * t], sr[2 * t + 1]
        ok = np.float32(1.0) if a * a + b * b <= limit2 else np.float32(0.0)
        keep[j] = ok
        c, d = vr[2 * t], vr[2 * t + 1]
        re = (a * c + b * d) * ok
        im = (b * c - a * d) * ok
        u[0, j], u[1, j] = re, im
        c, d = r1[2 * j], r1[2 * j + 1]
        u[2, j], u[3, j] = re * c - im * d, re * d + im * c
        c, d = r2[2 * j], r2[2 * j + 1]
        u[4, j], u[5, j] = re * c - im * d, re * d + im * c
    # The taps, wrapped at the block's ends as the transform they came from.
    f = np.empty((6, n), dtype=np.float32)
    for k in range(3):
        for j in range(n):
            i = start + j - (k - 1) * lag
            if i < 0:
                i += L
            elif i >= L:
                i -= L
            f[2 * k, j] = er[2 * i]
            f[2 * k + 1, j] = er[2 * i + 1]
    y = np.empty((3, 9), dtype=np.complex128)
    G = np.empty((9, 9), dtype=np.complex128)
    xk = x[start:stop]
    for c in range(3):
        ur, ui = u[2 * c], u[2 * c + 1]
        for k in range(3):
            fr, fi = f[2 * k], f[2 * k + 1]
            s0r = s0i = s1r = s1i = s2r = s2i = 0.0
            for j in range(n):
                xt = xk[j]
                re = ur[j] * fr[j] - ui[j] * fi[j]
                im = ur[j] * fi[j] + ui[j] * fr[j]
                s0r += re
                s0i += im
                re *= xt
                im *= xt
                s1r += re
                s1i += im
                s2r += re * xt
                s2i += im * xt
            y[c, 3 * k] = complex(s0r, s0i)
            y[c, 3 * k + 1] = complex(s1r, s1i)
            y[c, 3 * k + 2] = complex(s2r, s2i)
    m = np.empty(5, dtype=np.complex128)
    for k in range(3):
        for h in range(k, 3):
            ar, ai, br, bi = f[2 * k], f[2 * k + 1], f[2 * h], f[2 * h + 1]
            s0r = s0i = s1r = s1i = s2r = s2i = 0.0
            s3r = s3i = s4r = s4i = 0.0
            for j in range(n):
                xt = xk[j]
                x2 = xt * xt
                re = (ar[j] * br[j] + ai[j] * bi[j]) * keep[j]
                im = (ai[j] * br[j] - ar[j] * bi[j]) * keep[j]
                s0r += re
                s0i += im
                s1r += re * xt
                s1i += im * xt
                s2r += re * x2
                s2i += im * x2
                s3r += re * xt * x2
                s3i += im * xt * x2
                s4r += re * x2 * x2
                s4i += im * x2 * x2
            m[0], m[1], m[2] = complex(s0r, s0i), complex(s1r, s1i), complex(s2r, s2i)
            m[3], m[4] = complex(s3r, s3i), complex(s4r, s4i)
            for a_ in range(3):
                for b_ in range(3):
                    G[3 * k + a_, 3 * h + b_] = m[a_ + b_]
                    G[3 * h + b_, 3 * k + a_] = np.conj(m[a_ + b_])
    return y, G


@njit(cache=True, nogil=True, fastmath=True)
def efm_image_line(pv, efm, lag, x, c):
    """Re(sum c[3 * k + m] * q[k, m]) over the whole block, the basis q as
    efm_image_project's."""
    L = len(pv)
    vr = pv.view(np.float32)
    er = efm.view(np.float32)
    line = np.zeros(L, dtype=np.float32)
    for k in range(3):
        a0, b0 = np.float32(c[3 * k].real), np.float32(c[3 * k].imag)
        a1, b1 = np.float32(c[3 * k + 1].real), np.float32(c[3 * k + 1].imag)
        a2, b2 = np.float32(c[3 * k + 2].real), np.float32(c[3 * k + 2].imag)
        d = (k - 1) * lag
        for t in range(L):
            i = t - d
            if i < 0:
                i += L
            elif i >= L:
                i -= L
            xt = x[t]
            wr = (a2 * xt + a1) * xt + a0
            wi = (b2 * xt + b1) * xt + b0
            pr = vr[2 * t] * er[2 * i] + vr[2 * t + 1] * er[2 * i + 1]
            pi = vr[2 * t + 1] * er[2 * i] - vr[2 * t] * er[2 * i + 1]
            line[t] += wr * pr - wi * pi
    return line


@njit(cache=True, nogil=True)
def unwrap_hilbert32(hilbert, freq_hz):
    """unwrap_hilbert for a complex64 analytic signal, in single precision.

    The discriminator is local - each output is the argument of one
    conjugate product of neighbouring samples - so nothing accumulates and
    float32 costs only its own rounding: the product's argument is good to
    a few 1e-7 rad, against the ~4e-4 rad per sample of one 10-bit step of
    PAL video at 20 MSPS (8 kHz/IRE, ~1.4 kHz per step).  The scale to Hz
    and the wrap into [0, freq_hz) stay in float32 too, so the result never
    widens to float64.
    """
    n = len(hilbert)
    out = np.empty(n, dtype=np.float32)
    scale = np.float32(freq_hz / tau)
    t32 = np.float32(tau)
    out[0] = np.float32(0.0)
    for i in range(1, n):
        a = hilbert[i]
        b = hilbert[i - 1]
        # a * conj(b), written out so it stays complex64
        re = a.real * b.real + a.imag * b.imag
        im = a.imag * b.real - a.real * b.imag
        d = np.arctan2(im, re)
        if d < 0:
            d += t32
        out[i] = d * scale
    return out


def fft_determine_slices(center, min_bandwidth, freq_hz, bins_in):
    """ returns the # of sub-bins needed to get center+/-min_bandwidth.
        The returned lowbin is the first bin (symmetrically) needed to be saved.

        This will need to be 'flipped' using fft_slice to get the trimmed set
    """

    # compute the width of each bin
    binwidth = freq_hz / bins_in

    cbin = nb_round(center / binwidth)

    # compute the needed number of fft bins...
    bbins = nb_round(min_bandwidth / binwidth)
    # ... and round that up to the next power of two
    nbins = 2 * (2 ** math.ceil(math.log2(bbins * 2)))

    lowbin = cbin - (nbins // 4)

    cut_freq = binwidth * nbins

    return lowbin, nbins, cut_freq


def fft_do_slice(fdomain, lowbin, nbins, blocklen):
    """ Uses lowbin and nbins as returned from fft_determine_slices to
        cut the fft

        Raises ValueError if the band starts below DC or runs past Nyquist:
        a negative lowbin would index from the end of the spectrum, and a
        band past Nyquist overlaps its own mirror, both silently wrong
        slices (as fft_do_slice_half refuses the same). """
    nbins_half = nbins // 2
    if lowbin < 0 or lowbin + nbins_half > blocklen // 2:
        raise ValueError(
            "bins %d..%d fall outside the positive half of a %d-sample block"
            % (lowbin, lowbin + nbins_half, blocklen)
        )
    return np.concatenate(
        [
            fdomain[lowbin : lowbin + nbins_half],
            fdomain[blocklen - lowbin - nbins_half : blocklen - lowbin],
        ]
    )


def fft_do_slice_half(half, lowbin, nbins, blocklen):
    """``fft_do_slice`` of a real block's spectrum, from its rfft.

    ``half`` is the positive-frequency half (length ``blocklen // 2 + 1``) of
    the transform of a real signal, so the negative-frequency bins the slice
    needs are ``full[blocklen - j] == conj(half[j])``.  Reading them straight
    off the half is bit-for-bit what slicing the mirrored whole spectrum gave,
    and saves demodblock building that mirror at all.

    Raises ValueError if the requested band would run past Nyquist, where the
    conjugate relation stops holding - the whole-spectrum version would wrap
    around into the mirror and return a silently wrong slice.
    """
    nbins_half = nbins // 2
    highbin = lowbin + nbins_half
    if half.shape[0] != blocklen // 2 + 1:
        raise ValueError(
            "half spectrum of %d bins is not the rfft of a %d-sample block"
            % (half.shape[0], blocklen)
        )
    if lowbin < 0 or highbin > blocklen // 2:
        raise ValueError(
            "bins %d..%d fall outside the positive half of a %d-sample block"
            % (lowbin, highbin, blocklen)
        )
    return np.concatenate(
        [
            half[lowbin:highbin],
            np.conj(half[lowbin + 1 : highbin + 1])[::-1],
        ]
    )


def overlap_save_fft(data, blocklen=32768, blockcut_begin=1024, blockcut_end=512):
    '''
    overlap/save [i]fft functions for testing.  use in a jupyter notebook or similar
    like this:

    f = overlap_save_fft(fields[0].dspicture)
    invf = overlap_save_ifft(f, round=True).astype(np.uint16)
    sum(invf != fields[0].dspicture) # should be 0
    '''
    blockstride = blocklen - blockcut_begin - blockcut_end

    numblocks = (len(data) // blockstride) + 1

    # return the length as the first element so we can reconstruct the original data
    # with the correct length in overlap_save_ifft
    fft_out = [len(data)]
    for i in range(numblocks):
        blockstart = i * blockstride
        dcut = data[blockstart : blockstart + blocklen]
        if len(dcut) < blocklen:
            pad = np.full(blocklen - len(dcut), 0, dtype=dcut.dtype)
            dcut = np.concatenate((dcut, pad))

        fft_out.append(np.fft.fft(dcut))

    return fft_out


def overlap_save_ifft(ffts, blockcut_begin=1024, blockcut_end=512, round=False):
    # blocklen is inferred from fft size
    data_out = []

    for i, f in enumerate(ffts[1:]):
        invf = np.fft.ifft(f).real
        if round:
            invf = np.round(invf)
        if not i:
            data_out.append(invf[:-blockcut_end])
        else:
            data_out.append(invf[blockcut_begin:-blockcut_end])

    return np.concatenate(data_out)[:ffts[0]]
